# param2waverom

Builds the **32 MiB wave ROM** used by the SD-80 / SD-90 from `param.dat`, the sample
container that ships with the "SD-20 MIDI File Converter".

```
cargo build --release
target/release/param2waverom param.dat
```

- first argument: path to `param.dat`
- second argument: output path (default `waverom.bin`)
- on success it prints nothing and exits 0; failures print one message to stderr and exit 1

Rust 2021, no dependency crates. `cargo test --release` runs the unit tests.

## Loading it in an emulator

The output is a valid 32 MiB wave ROM, but it is not a copy of a factory dump: its CRC32
is `7c374d62` instead of `69b9d8fd`, because the 137,319 bytes described below are
zero-filled. An emulator that identifies its ROM images by checksum will therefore
reject it when it is simply dropped into a ROM directory.

- **If the emulator has an option to give a wave ROM path explicitly**, pass the generated file there.
- **If it has no such option**, its ROM handling has to be edited: accept the wave ROM by
  role and size instead of by checksum, or add CRC32 `7c374d62` to the set of wave ROMs
  accepted for this machine.

## The one tone that is not reproduced: `Gt/BsNz MENU`

In the generated ROM **MSB 81 / LSB 0 / PC 128 (`Gt/BsNz MENU`) is silent**.

- the tone is built from the 14 samples of the waveform `Bs_Gt PlayNz`
  (sample numbers 2212-2225, keys 60-81, 137,319 bytes in total)
- those samples are not in `param.dat` at all (the same waveform zone is empty there),
  so they stay zero-filled in the generated ROM

No other tone uses those samples, so everything else sounds the same as with a real dump.

## What the output contains

32 MiB, fixed size. A real dump is 33,554,432 bytes with CRC32 `69b9d8fd` (the SD-80 and
the SD-90 are wired with the same wave ROM chip). The generated file differs from it in
137,319 bytes (0.41%), and every one of those bytes belongs to the 14 `Bs_Gt PlayNz`
samples:

```
generated ROM  ==  real dump with the 14 Bs_Gt PlayNz samples zero-filled
CRC32            7c374d62
```

## How it works

1. The PCM in `param.dat` is unpacked with a byte permutation inside each 256-byte
   block (`src/param_container.rs`); the permutation table is the 256 bytes at offset
   `0x18`.

   ```
   dst[i] = src[(i & ~0xff) + SHUFFLE[i & 0xff]]
   ```

   The result matches a real SDRAM dump. The 32-byte runtime image header is not part of
   the wave ROM file, so the expanded image already uses the wave ROM's own address space.
2. Where the machine reads PCM and its 4-bit exponents is decided by the tone table in
   the FLASH (program flash), and the `param.dat` build packed the PCM at different
   addresses. The wave ROM carries no sample table (searching a real dump for the table
   magic: 0 hits). Using the expanded image as the wave ROM directly therefore gives
   wrong sound everywhere.
3. So the map "param address -> wave ROM address" is embedded as data in
   `data/rom_relocation_runs.bin` and applied to the expanded image
   (`src/relocation_runs.rs`, `src/wave_rom_assembler.rs`).

   | What the table holds |
   |---|
   | `RelocationRun { source_in_param, destination_in_rom, length }` × 2,614 |
   | the DPCM exponent bytes too: one byte per 32 PCM bytes inside each 1 MiB page, at addresses separate from the PCM |
   | 65 bytes whose param-side counterpart could not be located, kept as literals |
   | nothing that would touch the 14 `Bs_Gt PlayNz` samples, which stay zero-filled |

## Regenerating the relocation table

`data/rom_relocation_runs.bin` can be rebuilt with:

```
python tools/generate_relocation_runs.py \
    --param ../param.dat \
    --wave-rom ../roms/waverom.bin \
    --samples-csv samples.csv
```

It needs a real wave ROM dump and a sample table CSV extracted from the FLASH tone
table (columns `sample,start,end`, start/end as hexadecimal byte addresses inside the
wave ROM). `--param-image` may replace `--param` when the expanded 32 MiB image is
already available.

The generator matches the param-side image against the dump address by address and
prints the remaining difference; it should be exactly the 14 `Bs_Gt PlayNz` samples
(137,319 bytes). The measurements above were taken with the sample table read from the
SD-90 program flash; a machine whose tone table places the same samples elsewhere needs
its own CSV.

## Files

| Path | Contents |
|---|---|
| `src/main.rs` | arguments and the param.dat → wave ROM flow |
| `src/param_container.rs` | param.dat parsing and PCM unpacking |
| `src/relocation_runs.rs` | reading of the embedded relocation table |
| `src/wave_rom_assembler.rs` | applying the table to build the wave ROM |
| `data/rom_relocation_runs.bin` | relocation table (embedded at build time) |
| `tools/generate_relocation_runs.py` | generator for that table |
