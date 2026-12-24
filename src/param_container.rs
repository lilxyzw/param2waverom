//! "SD-20 MIDI File Converter" に付属する param.dat コンテナ。
//!
//! 展開規則は実機ローダ (Midi2Wav.exe @0x004049a0 / 0x00404a00) の復号から確定した
//! 「256 バイトブロック内のバイト置換」だけで、展開結果は実機の SDRAM ダンプと
//! 100% 一致することを検証済み:
//!
//! ```text
//!   dst[i] = src[(i & !0xff) + SHUFFLE[i & 0xff]]
//! ```
//!
//! param.dat の PCM は 32 バイトのイメージヘッダを付けて SDRAM に置かれるが、
//! WAVE ROM ファイルそのものにはこのヘッダが含まれない。したがって本モジュールが
//! 返す展開結果は **WAVE ROM ファイルと同じ住所体系** (先頭が ROM の 0 番地) である。

use std::fs;
use std::path::Path;

const SHUFFLE_TABLE_OFFSET: usize = 0x18;
const SECTION_LIST_OFFSET: usize = 0x118;
const MIN_HEADER_SIZE: usize = SHUFFLE_TABLE_OFFSET + 256;
const BLOCK_SIZE: usize = 0x100;

pub struct ParamContainer {
    bytes: Vec<u8>,
    shuffle: [u8; BLOCK_SIZE],
    payload_offset: usize,
    payload_len: usize,
}

impl ParamContainer {
    pub fn load(path: &Path) -> Result<ParamContainer, String> {
        let bytes = fs::read(path).map_err(|e| format!("{}: read failed ({})", path.display(), e))?;
        let header_size = read_u32_le(&bytes, 0) as usize;
        if bytes.len() < MIN_HEADER_SIZE || !(MIN_HEADER_SIZE..=bytes.len()).contains(&header_size) {
            return Err(format!("not a param.dat container (header size {header_size:#x})"));
        }

        let shuffle = read_shuffle_table(&bytes)?;
        let (payload_offset, payload_len) = locate_pcm_payload(&bytes, header_size)?;

        Ok(ParamContainer {
            bytes,
            shuffle,
            payload_offset,
            payload_len,
        })
    }

    /// PCM を展開する。返る Vec の長さは payload_len (= WAVE ROM と同じ 32 MiB)。
    pub fn expand_pcm_payload(&self) -> Vec<u8> {
        let source = &self.bytes[self.payload_offset..self.payload_offset + self.payload_len];
        let mut expanded = vec![0u8; source.len()];
        for (block, destination) in source
            .chunks_exact(BLOCK_SIZE)
            .zip(expanded.chunks_exact_mut(BLOCK_SIZE))
        {
            for (position, &shuffle_index) in self.shuffle.iter().enumerate() {
                destination[position] = block[shuffle_index as usize];
            }
        }
        expanded
    }

    pub fn payload_len(&self) -> usize {
        self.payload_len
    }
}

fn read_u32_le(bytes: &[u8], at: usize) -> u32 {
    u32::from_le_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]])
}

fn read_shuffle_table(bytes: &[u8]) -> Result<[u8; BLOCK_SIZE], String> {
    let mut shuffle = [0u8; BLOCK_SIZE];
    shuffle.copy_from_slice(&bytes[SHUFFLE_TABLE_OFFSET..SHUFFLE_TABLE_OFFSET + BLOCK_SIZE]);
    let mut used = [false; BLOCK_SIZE];
    for &value in &shuffle {
        if used[value as usize] {
            return Err(format!(
                "the table at {SHUFFLE_TABLE_OFFSET:#x} is not a permutation of 0..255 (index {value} used twice)"
            ));
        }
        used[value as usize] = true;
    }
    Ok(shuffle)
}

/// ヘッダ内の (セクション位置, ペイロードサイズ) の対から、PCM セクションを探す。
/// PCM はペイロードが param.dat の末尾にちょうど届く唯一のセクションなので、
/// その条件だけで特定できる (ヘッダの残り部分は検証に必要な情報が無い)。
fn locate_pcm_payload(bytes: &[u8], header_size: usize) -> Result<(usize, usize), String> {
    let last_pair = header_size.saturating_sub(8);
    let mut position = SECTION_LIST_OFFSET.min(last_pair);
    while position + 8 <= header_size {
        let section_offset = read_u32_le(bytes, position) as usize;
        let payload_len = read_u32_le(bytes, position + 4) as usize;
        let payload_offset = section_offset + header_size;
        if payload_len >= BLOCK_SIZE && payload_offset + payload_len == bytes.len() {
            return Ok((payload_offset, payload_len));
        }
        position += 4;
    }
    Err("no PCM section found in param.dat".to_string())
}
