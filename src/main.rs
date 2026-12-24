mod param_container;
mod relocation_runs;
mod wave_rom_assembler;

use std::ffi::OsString;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

const DEFAULT_OUTPUT_NAME: &str = "waverom.bin";
const USAGE: &str = "usage: param2waverom <param.dat> [output wave ROM path (default waverom.bin)]";

fn main() -> ExitCode {
    let arguments: Vec<OsString> = std::env::args_os().skip(1).collect();
    let (param_path, output_path) = match read_argument_paths(&arguments) {
        Ok(paths) => paths,
        Err(message) => {
            eprintln!("{message}\n\n{USAGE}");
            return ExitCode::FAILURE;
        }
    };

    match write_wave_rom(&param_path, &output_path) {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
    }
}

fn read_argument_paths(arguments: &[OsString]) -> Result<(PathBuf, PathBuf), String> {
    let Some(param_path) = arguments.first() else {
        return Err("missing param.dat path".to_string());
    };
    if arguments.len() > 2 {
        return Err("too many arguments".to_string());
    }
    let output_path = arguments
        .get(1)
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(DEFAULT_OUTPUT_NAME));
    Ok((PathBuf::from(param_path), output_path))
}

fn write_wave_rom(param_path: &Path, output_path: &Path) -> Result<(), String> {
    let container = param_container::ParamContainer::load(param_path)?;
    if container.payload_len() != wave_rom_assembler::WAVE_ROM_SIZE {
        return Err(format!(
            "param.dat holds {} MiB of PCM, which is not a {} MiB wave ROM",
            container.payload_len() / (1 << 20),
            wave_rom_assembler::WAVE_ROM_SIZE / (1 << 20)
        ));
    }

    let param_image = container.expand_pcm_payload();
    let wave_rom = wave_rom_assembler::assemble_wave_rom(
        &param_image,
        &relocation_runs::embedded_relocation_table()?,
    );

    fs::write(output_path, &wave_rom)
        .map_err(|e| format!("{}: write failed ({})", output_path.display(), e))
}
