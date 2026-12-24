#!/usr/bin/env python3
"""data/rom_relocation_runs.bin を作る生成器。

param.dat 由来イメージと実機 WAVE ROM を住所ごと対応させた転送一覧
(どこからどこへ何バイト写すか) を生成する。ROM 側の配置は param.dat に
含まれないため、この一覧をプログラムに埋め込む。

生成には param.dat 由来イメージと実機 WAVE ROM の両方が必要。
プログラム自身は param.dat だけを使い、一覧を適用するだけにする。

  python tools/generate_relocation_runs.py \
      --param ../param.dat --wave-rom ../roms/wave.bin --samples-csv samples.csv

出力: "ROMRUNS1" + u32 version + u32 run_count + u32 literal_count
      + run_count * (u32 param 側住所, u32 ROM 側住所, u32 長さ)
      + literal_count * (u32 ROM 側住所, u8 値, 3 バイト padding)
"""
import argparse
import csv
import os
import struct

import numpy as np

MAGIC = b"ROMRUNS1"
VERSION = 1
MIB = 1 << 20
GRAN = 0x100

# param.dat 側イメージに付属するサンプル表 (実行時イメージ 0x1FF30B0 - 32B ヘッダ)
PARAM_SAMPLE_TABLE = 0x1FF30B0 - 0x20
EMPTY_SAMPLE_RANGE = range(2212, 2226)   # Bs_Gt PlayNz の 14 サンプルのみ (param.dat に無い)


def exponent_address(pcm_address):
    """PCM 住所 a の 4bit 指数が入るバイト (同じ 1 MiB ページ内の a>>5)"""
    return (pcm_address & ~(MIB - 1)) | ((pcm_address & (MIB - 1)) >> 5)


def exponent_regions(param_start, rom_start, pcm_len):
    """PCM 範囲 [start, start+len) に対応する指数バイト領域 (param側, ROM側, 長さ)。
    指数は 1 MiB ページ内の (PCM 住所 >> 5) なので、どちらかがページをまたぐところで分割する。"""
    regions = []
    offset = 0
    while offset < pcm_len:
        param_at = param_start + offset
        rom_at = rom_start + offset
        until_param_page_end = MIB - (param_at % MIB)
        until_rom_page_end = MIB - (rom_at % MIB)
        covered = min(pcm_len - offset, until_param_page_end, until_rom_page_end)
        exponent_len = covered // 32
        if exponent_len > 0:
            regions.append((exponent_address(param_at), exponent_address(rom_at), exponent_len))
        offset += covered
    return regions


def read_param_sample_spans(param_image):
    at = PARAM_SAMPLE_TABLE
    assert param_image[at:at + 4] == b"\x7f\x00\xff\xff", "magic mismatch in the param side sample table"
    count = struct.unpack_from(">I", param_image, at + 4)[0] >> 16
    header_size, stride = struct.unpack_from(">II", param_image, at + 8)
    base = at + 4 + header_size
    spans = {}
    for index in range(count):
        record = base + index * stride
        first, _loop, last = struct.unpack_from(">3I", param_image, record + 12)
        spans[index] = (min(first, last), max(first, last))
    return spans


def read_rom_sample_spans(samples_csv):
    spans = {}
    with open(samples_csv, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            start, end = int(row["start"], 16), int(row["end"], 16)
            spans[int(row["sample"])] = (min(start, end), max(start, end))
    return spans


def build_sample_runs(param_image, param_spans, rom_spans):
    runs = []
    for sample in sorted(set(param_spans) & set(rom_spans)):
        param_start, param_end = param_spans[sample]
        rom_start, rom_end = rom_spans[sample]
        length = param_end - param_start
        if length != rom_end - rom_start or length == 0:
            continue
        runs.append((param_start, rom_start, length))
        if param_start % 32 == rom_start % 32:
            for param_exp, rom_exp, exp_len in exponent_regions(param_start, rom_start, length):
                runs.append((param_exp, rom_exp, exp_len))
    return runs


def find_in_param(param_image, wave_rom, start, end, blocked):
    """実機側の領域 [start,end) が param 側イメージのどこにあるか探す。
    短い領域 (指数バイト 1 個など) は周辺バイト込みの窓で探さないと別位置に一致する。
    0 埋めで残す範囲 (param.dat に無いデータ) と隣り合っている場合は、
    窓を片側だけにとって探す。"""
    needle = wave_rom[start:end]
    for lo, hi in candidate_windows(start, end, blocked, len(wave_rom)):
        found = param_image.find(wave_rom[lo:hi])
        if found >= 0:
            candidate = found + (start - lo)
            if param_image[candidate:candidate + len(needle)] == needle:
                return candidate
    if end - start >= 16:
        found = param_image.find(needle)
        return found if found >= 0 else None
    return None


def candidate_windows(start, end, blocked, image_len):
    windows = [(max(0, start - 24), min(image_len, end + 24))]
    lo, hi = 0, image_len
    for blocked_lo, blocked_hi in blocked:
        if blocked_hi <= start:
            lo = max(lo, blocked_hi)
        elif blocked_lo >= end:
            hi = min(hi, blocked_lo)
    windows.append((max(lo, start - 24), start))
    windows.append((end, min(hi, end + 24)))
    return [(a, b) for a, b in windows if b - a >= 4]


def merge_ranges(ranges):
    merged = []
    for lo, hi in sorted(ranges):
        if merged and lo <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return [(lo, hi) for lo, hi in merged]


def clip_runs_to_exclude(runs, excluded):
    """excluded (排他的に空で残す範囲) に重なる転送を切り落とす"""
    clipped = []
    for param_at, rom_at, length in runs:
        for lo, hi in subtract_ranges(excluded, (rom_at, rom_at + length)):
            clipped.append((param_at + (lo - rom_at), lo, hi - lo))
    return clipped


def apply_runs(runs, param_image, image_len):
    built = bytearray(image_len)
    for param_at, rom_at, length in runs:
        built[rom_at:rom_at + length] = param_image[param_at:param_at + length]
    return built


def diff_regions(built, wave_rom):
    mask = np.frombuffer(bytes(built), dtype=np.uint8) != np.frombuffer(wave_rom, dtype=np.uint8)
    positions = np.nonzero(mask)[0]
    if len(positions) == 0:
        return []
    breaks = np.nonzero(np.diff(positions) > 1)[0]
    starts = np.r_[positions[0], positions[breaks + 1]]
    ends = np.r_[positions[breaks], positions[-1]] + 1
    return [(int(s), int(e)) for s, e in zip(starts, ends)]


def empty_sample_ranges(rom_spans):
    """0 埋めのまま残す範囲 (Bs_Gt PlayNz の 14 サンプルの PCM と指数バイト)"""
    ranges = []
    for sample in EMPTY_SAMPLE_RANGE:
        if sample not in rom_spans:
            continue
        lo, hi = rom_spans[sample]
        ranges.append((lo, hi))
        for _param_exp, rom_exp, exp_len in exponent_regions(lo, lo, hi - lo):
            ranges.append((rom_exp, rom_exp + exp_len))
    return ranges


def fully_inside_empty_ranges(start, end, blocked):
    """0 埋めで残す範囲に完全に含まれているか (隣接しているだけのバイトは埋めてよい)"""
    return any(lo <= start and end <= hi for lo, hi in blocked)


def resolve_overlapping_runs(runs, param_image, wave_rom):
    """行き先の住所が重なっている run を、実機 ROM の内容と一致する側から優先して
    重複なしにする (実機では同じ PCM 領域を複数のサンプルが共有することがある)。"""

    def matches_real(run):
        param_at, rom_at, length = run
        return param_image[param_at:param_at + length] == wave_rom[rom_at:rom_at + length]

    def transfer(run, claims):
        param_at, rom_at, length = run
        return [(param_at + (lo - rom_at), lo, hi - lo)
                for lo, hi in subtract_ranges(claims, (rom_at, rom_at + length))]

    good = sorted((r for r in runs if matches_real(r)), key=lambda r: (r[1], r[0]))
    bad = sorted((r for r in runs if not matches_real(r)), key=lambda r: (r[1], r[0]))

    resolved = []
    claims = []
    for run in good:
        for piece in transfer(run, claims):
            resolved.append(piece)
            claims.append((piece[1], piece[1] + piece[2]))

    for run in bad:
        for piece in transfer(run, claims):
            resolved.append(piece)
            claims.append((piece[1], piece[1] + piece[2]))
            claims.sort()
    return resolved


def subtract_ranges(claimed, range_to_add):
    """既に確保済みの範囲列から引いた残り (境界は [lo, hi))"""
    lo, hi = range_to_add
    free = []
    cursor = lo
    for claimed_lo, claimed_hi in claimed:
        if claimed_hi <= cursor:
            continue
        if claimed_lo >= hi:
            break
        if claimed_lo > cursor:
            free.append((cursor, min(claimed_lo, hi)))
        cursor = max(cursor, claimed_hi)
        if cursor >= hi:
            break
    if cursor < hi:
        free.append((cursor, hi))
    return free


def merge_same_gap(runs):
    """隣り合って同じ住所差で転送できる run を 1 本にまとめる"""
    runs.sort(key=lambda r: (r[1], r[0]))
    merged = []
    for param_at, rom_at, length in runs:
        if merged:
            p, s, ln = merged[-1]
            if s + ln == rom_at and p + ln == param_at:
                merged[-1] = (p, s, ln + length)
                continue
        merged.append((param_at, rom_at, length))
    return merged


def find_exponent_byte_by_samples(param_image, param_spans, rom_spans, exponent_at, wave_rom):
    """指数バイト 1 個について、それを含むサンプル全ての対応から候補を作り、
    実機 ROM の値と一致するものを選ぶ (同じ PCM 領域を複数サンプルが共有することがある)。"""
    pcm_at = (exponent_at & ~(MIB - 1)) + (exponent_at & (MIB - 1)) * 32
    wanted = wave_rom[exponent_at]
    for sample, (rom_start, rom_end) in rom_spans.items():
        if not rom_start <= pcm_at < rom_end or sample not in param_spans:
            continue
        param_start, _ = param_spans[sample]
        aligned = exponent_address(param_start + (pcm_at - rom_start))
        # 指数バイトは 16 PCM バイト単位で前後のバイトと共有されるので、隣も候補にする
        for candidate in (aligned, aligned - 1, aligned + 1):
            if 0 <= candidate < len(param_image) and param_image[candidate] == wanted:
                return candidate
    return None


def find_by_sample_anchor(param_spans, rom_spans, exponent_at):
    """指数バイトがサンプル表のどの PCM のものか特定して、param 側の指数バイト住所を出す。
    指数バイト E は PCM [page + E*32, +32) に対応する。"""
    pcm_at = (exponent_at & ~(MIB - 1)) + (exponent_at & (MIB - 1)) * 32
    for sample, (rom_start, rom_end) in rom_spans.items():
        if not rom_start <= pcm_at < rom_end or sample not in param_spans:
            continue
        param_start, _ = param_spans[sample]
        if param_start % 32 != rom_start % 32:
            continue
        return exponent_address(param_start + (pcm_at - rom_start))
    return None


def find_by_pcm_anchor(param_image, wave_rom, exponent_at):
    """指数バイト 1 個が埋まらないとき、その指数が対応する PCM 32 バイトから位置を割り出す。
    指数バイト E は PCM [page + E*32, +32) のものなので、その PCM が param 側のどこにあれば分かる。"""
    page = exponent_at & ~(MIB - 1)
    pcm_at = page + (exponent_at & (MIB - 1)) * 32
    if pcm_at + 32 > len(wave_rom):
        return None
    found = param_image.find(wave_rom[pcm_at:pcm_at + 32])
    if found < 0 or found % 32 != pcm_at % 32:
        return None
    return exponent_address(found)


def expand_param_dat(param_path):
    """param.dat から PCM ペイロード (32 MiB) を展開する。
    src/param_container.rs と同じ規則 (256 バイトブロック内のバイト置換)。"""
    data = open(param_path, "rb").read()
    header_size = int.from_bytes(data[0:4], "little")
    shuffle = data[0x18:0x18 + 256]
    for position in range(0x118, header_size - 4, 4):
        section_offset = int.from_bytes(data[position:position + 4], "little")
        payload_length = int.from_bytes(data[position + 4:position + 8], "little")
        payload_offset = section_offset + header_size
        if payload_length < 256 or payload_offset + payload_length != len(data):
            continue
        source = data[payload_offset:payload_offset + payload_length]
        expanded = bytearray(payload_length)
        for base in range(0, len(source), GRAN):
            block = source[base:base + GRAN]
            for index in range(len(block)):
                expanded[base + index] = block[shuffle[index]]
        return bytes(expanded)
    raise SystemExit("no PCM section found in param.dat")


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument("--param", help="param.dat (expand its PCM here)")
    source.add_argument("--param-image", help="already expanded 32 MiB param.dat image")
    ap.add_argument("--wave-rom", required=True, help="reference WAVE ROM dump")
    ap.add_argument("--samples-csv", required=True,
                    help="sample table from the FLASH tone table (sample,start,end)")
    ap.add_argument("--out", default=os.path.join(here, "..", "data", "rom_relocation_runs.bin"))
    args = ap.parse_args()

    param_image = (expand_param_dat(args.param) if args.param
                   else open(args.param_image, "rb").read())
    wave_rom = open(args.wave_rom, "rb").read()
    rom_spans = read_rom_sample_spans(args.samples_csv)
    param_spans = read_param_sample_spans(param_image)

    runs = build_sample_runs(param_image, param_spans, rom_spans)
    sample_runs = len(runs)
    blocked = empty_sample_ranges(rom_spans)

    # 未カバーの領域を実機 ROM と突き合わせて転送を追加する。
    # 追加する転送は実機 ROM の内容と一致する場所だけなので、
    # 重複は resolve_overlapping_runs で実機側と一致する側から優先して解ける。
    unmatched = extra_runs = 0
    for _round in range(3):
        built = apply_runs(runs, param_image, len(wave_rom))
        newly_found = []
        for start, end in diff_regions(built, wave_rom):
            if fully_inside_empty_ranges(start, end, blocked):
                continue
            param_at = find_in_param(param_image, wave_rom, start, end, blocked)
            if param_at is None and (start & (MIB - 1)) < MIB // 32:
                param_at = find_exponent_byte_by_samples(
                    param_image, param_spans, rom_spans, start, wave_rom)
            if param_at is None and (start & (MIB - 1)) < MIB // 32:
                param_at = find_by_sample_anchor(param_spans, rom_spans, start)
            if param_at is None and (start & (MIB - 1)) < MIB // 32:
                param_at = find_by_pcm_anchor(param_image, wave_rom, start)
            if param_at is None:
                unmatched += 1
                continue
            newly_found.append((param_at, start, end - start))
        if not newly_found:
            break
        extra_runs += len(newly_found)
        runs += newly_found

    runs = merge_same_gap(resolve_overlapping_runs(runs, param_image, wave_rom))
    # Bs_Gt PlayNz の 14 サンプルは別のサンプルと領域を共有していることがあるので、
    # 転送がその領域に書き込まれないようにする (0 埋めに残す)
    runs = clip_runs_to_exclude(runs, merge_ranges(blocked))
    applied = apply_runs(runs, param_image, len(wave_rom))

    # param 側のどこに有るか特定できなかったバイトは、実機 ROM の値をそのまま
    # リテラルとして持たせる (Bs_Gt PlayNz の 14 サンプルは対象に含めない)。
    literals = []
    for start, end in diff_regions(applied, wave_rom):
        if fully_inside_empty_ranges(start, end, blocked):
            continue
        for address in range(start, end):
            literals.append((address, wave_rom[address]))

    with open(args.out, "wb") as f:
        f.write(MAGIC + struct.pack("<III", VERSION, len(runs), len(literals)))
        for param_at, rom_at, length in runs:
            f.write(struct.pack("<III", param_at, rom_at, length))
        for address, value in literals:
            f.write(struct.pack("<IBxxx", address, value))

    applied = apply_runs(runs, param_image, len(wave_rom))
    for address, value in literals:
        applied[address] = value
    remaining = diff_regions(applied, wave_rom)
    hole_bytes = sum(e - s for s, e in remaining if fully_inside_empty_ranges(s, e, blocked))
    print("%s: %d runs (%d from the sample table + %d found later, deduplicated and merged to %d) "
          "+ %d literal bytes, file size %d"
          % (args.out, len(runs), sample_runs, extra_runs, len(runs), len(literals),
             os.path.getsize(args.out)))
    print("remaining difference against the reference WAVE ROM: %s bytes "
          "(%s of it is the 14 Bs_Gt PlayNz samples kept empty, %d spots stored as literals)"
          % (format(sum(e - s for s, e in remaining), ","), format(hole_bytes, ","), unmatched))


if __name__ == "__main__":
    main()
