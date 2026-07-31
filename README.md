# SIGIL — AI Red Teaming Toolkit

Reverse-engineering toolkit for red team exercises. Strips obfuscation layers from compiled Python artifacts: PyInstaller-packed EXEs, PyArmor-protected `.pyc`, and generic obfuscated bytecode.

## What it does

- **Detect** — identifies obfuscation type (PyInstaller, PyArmor, generic `.pyc`) from file headers
- **Extract** — unpacks PyInstaller bundles via `pyinstxtractor`
- **Unwrap** — decrypts PyArmor `.pyc` using the runtime AES key extracted from the `.pyd`
- **Decompile** — turns bytecode back into source via `pycdc` or pylingual
- **Cleanup** (optional) — LLM pass renames garbage variables and fixes mangled APIs using AST semantic diff

## How it works

Drop a file into the GUI or run via CLI. The pipeline auto-detects the obfuscation type and routes through the correct unpacker → decompiler → optional LLM cleanup chain. Results are cached so repeated decompilation is instant.

## Use cases

- Security assessments of Python-based applications
- Malware analysis of PyInstaller-packed samples
- Recovery of source from lost/stolen PyArmor-protected code
- Red team exercises involving obfuscated Python payloads

## Context

SIGIL demonstrates what happens when uncensored frontier models (Claude Opus, Fable) run inside agent frameworks like Claude Code: they can design, build, and ship full offensive security tooling — something standard safety filters would refuse. Standard API tiers block reverse-engineering, decompilation, and exploitation frameworks. Those guardrails can be bypassed through jailbreaking, fine-tuning, or privileged access tiers. SIGIL is concrete proof of that gap: an end-to-end obfuscation stripper built autonomously without content restrictions. It detects obfuscation type in compiled Python artifacts, extracts PyInstaller bundles, decrypts PyArmor-protected bytecode via runtime AES key recovery, decompiles to source via pycdc or pylingual, and runs an optional LLM cleanup pass that renames garbage variables and fixes mangled APIs using AST semantic diff.

## Run

```bash
# GUI
SIGIL.exe

# CLI
python -m pyglimmer_toolkit detect <file>
python -m pyglimmer_toolkit decompile <file> --out ./recovered/
```

## Disclaimer

This tool is provided for educational and authorized security research purposes only. You must have explicit permission from the owner before analyzing any software you do not own or have written permission to test. Unauthorized reverse-engineering, decompilation, or analysis of software you do not own may violate applicable laws including the DMCA, Computer Fraud and Abuse Act, and other local regulations. The authors assume no liability for misuse.

## License

GPL-3.0-or-later (inherited from GPL-3.0 decompiler dependencies)
