//! param.dat 由来イメージから WAVE ROM への転送一覧。
//!
//! 実機 (SD-80 / SD-90) が PCM と 4bit 指数を置く住所は param.dat には書かれていない
//! (param.dat 側ビルドは別の住所に詰めている) ため、転送一覧をデータとして埋め込む。
//! 生成手順は `tools/generate_relocation_runs.py` にあり、実機 WAVE ROM と
//! param.dat 由来イメージを突き合わせて作られる。
//!
//! 実機側にだけある `Bs_Gt PlayNz` の 14 サンプルは param.dat に含まれないので、
//! 一覧に含まれず、生成される ROM では 0 埋めのまま残る。

const EMBEDDED_BYTES: &[u8] = include_bytes!("../data/rom_relocation_runs.bin");

const TABLE_MAGIC: &[u8; 8] = b"ROMRUNS1";
const TABLE_VERSION: u32 = 1;
const RUN_SIZE: usize = 12;
const LITERAL_SIZE: usize = 8;
const HEADER_SIZE: usize = 20;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RelocationRun {
    pub source_in_param: usize,
    pub destination_in_rom: usize,
    pub length: usize,
}

/// param.dat 内で対応する場所を特定できなかったバイト (生成時に実機ダンプから写した値)
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RomByteLiteral {
    pub destination_in_rom: usize,
    pub value: u8,
}

pub struct RelocationTable {
    pub runs: Vec<RelocationRun>,
    pub literals: Vec<RomByteLiteral>,
}

pub fn embedded_relocation_table() -> Result<RelocationTable, String> {
    if EMBEDDED_BYTES.len() < HEADER_SIZE || &EMBEDDED_BYTES[..TABLE_MAGIC.len()] != TABLE_MAGIC {
        return Err("embedded relocation table has an unexpected magic".to_string());
    }
    let version = read_u32_le(EMBEDDED_BYTES, 8);
    let run_count = read_u32_le(EMBEDDED_BYTES, 12) as usize;
    let literal_count = read_u32_le(EMBEDDED_BYTES, 16) as usize;
    let literals_start = HEADER_SIZE + run_count * RUN_SIZE;
    if version != TABLE_VERSION
        || literals_start + literal_count * LITERAL_SIZE > EMBEDDED_BYTES.len()
    {
        return Err(format!(
            "embedded relocation table is malformed (version {version}, run_count {run_count}, literal_count {literal_count})"
        ));
    }

    let runs = (0..run_count)
        .map(|index| {
            let record = HEADER_SIZE + index * RUN_SIZE;
            RelocationRun {
                source_in_param: read_u32_le(EMBEDDED_BYTES, record) as usize,
                destination_in_rom: read_u32_le(EMBEDDED_BYTES, record + 4) as usize,
                length: read_u32_le(EMBEDDED_BYTES, record + 8) as usize,
            }
        })
        .collect();

    let literals = (0..literal_count)
        .map(|index| {
            let record = literals_start + index * LITERAL_SIZE;
            RomByteLiteral {
                destination_in_rom: read_u32_le(EMBEDDED_BYTES, record) as usize,
                value: EMBEDDED_BYTES[record + 4],
            }
        })
        .collect();

    Ok(RelocationTable { runs, literals })
}

fn read_u32_le(bytes: &[u8], at: usize) -> u32 {
    u32::from_le_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]])
}
