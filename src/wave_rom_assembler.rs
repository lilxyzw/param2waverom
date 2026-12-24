//! param.dat 由来イメージに埋め込み転送一覧を適用して WAVE ROM を組み立てる。
//!
//! 一覧がカバーしない場所 (param.dat に含まれない `Bs_Gt PlayNz` の 14 サンプル) は
//! 0 埋めのまま残る。

use crate::relocation_runs::RelocationTable;

pub const WAVE_ROM_SIZE: usize = 0x0200_0000;

pub fn assemble_wave_rom(param_image: &[u8], relocation: &RelocationTable) -> Vec<u8> {
    let mut wave_rom = vec![0u8; WAVE_ROM_SIZE];
    for run in &relocation.runs {
        copy_run(param_image, run, &mut wave_rom);
    }
    apply_literals(&relocation.literals, &mut wave_rom);
    wave_rom
}

fn copy_run(param_image: &[u8], run: &crate::relocation_runs::RelocationRun, wave_rom: &mut [u8]) {
    let source_ends = run.source_in_param.checked_add(run.length);
    let destination_ends = run.destination_in_rom.checked_add(run.length);
    let within_range = source_ends
        .map(|end| end <= param_image.len())
        .unwrap_or(false)
        && destination_ends
            .map(|end| end <= wave_rom.len())
            .unwrap_or(false);
    if !within_range {
        return;
    }
    wave_rom[run.destination_in_rom..destination_ends.unwrap()]
        .copy_from_slice(&param_image[run.source_in_param..source_ends.unwrap()]);
}

fn apply_literals(literals: &[crate::relocation_runs::RomByteLiteral], wave_rom: &mut [u8]) {
    for literal in literals {
        if literal.destination_in_rom < wave_rom.len() {
            wave_rom[literal.destination_in_rom] = literal.value;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::relocation_runs::{RelocationRun, RomByteLiteral};

    fn run(source: usize, destination: usize, length: usize) -> RelocationRun {
        RelocationRun {
            source_in_param: source,
            destination_in_rom: destination,
            length,
        }
    }

    fn table(runs: Vec<RelocationRun>, literals: Vec<RomByteLiteral>) -> RelocationTable {
        RelocationTable { runs, literals }
    }

    #[test]
    fn each_run_lands_at_its_rom_address() {
        let mut param_image = vec![0u8; 0x100];
        param_image[0x10..0x20].fill(0xab);
        param_image[0x40..0x50].fill(0xcd);

        let wave_rom = assemble_wave_rom(
            &param_image,
            &table(vec![run(0x10, 0x900, 0x10), run(0x40, 0x800, 0x10)], vec![]),
        );

        assert_eq!(&wave_rom[0x900..0x910], &[0xab; 0x10]);
        assert_eq!(&wave_rom[0x800..0x810], &[0xcd; 0x10]);
        assert_eq!(wave_rom.iter().filter(|&&b| b != 0).count(), 0x20);
    }

    #[test]
    fn not_covered_by_any_run_stays_zero() {
        let param_image = vec![0xab_u8; 0x40];
        let wave_rom = assemble_wave_rom(&param_image, &table(vec![run(0, 0x100, 0x10)], vec![]));
        assert_eq!(&wave_rom[0x110..0x120], &[0; 0x10]);
    }

    #[test]
    fn run_outside_the_param_image_is_skipped() {
        let param_image = vec![0xab_u8; 0x10];
        let wave_rom = assemble_wave_rom(&param_image, &table(vec![run(0, 0x100, 0x40)], vec![]));
        assert_eq!(&wave_rom[0x100..0x140], &[0; 0x40]);
    }

    #[test]
    fn literal_wins_over_the_run_that_covers_it() {
        let param_image = vec![0xab_u8; 0x40];
        let wave_rom = assemble_wave_rom(
            &param_image,
            &table(
                vec![run(0, 0x100, 0x10)],
                vec![RomByteLiteral {
                    destination_in_rom: 0x104,
                    value: 0x7f,
                }],
            ),
        );
        assert_eq!(&wave_rom[0x100..0x104], &[0xab; 4]);
        assert_eq!(wave_rom[0x104], 0x7f);
    }
}
