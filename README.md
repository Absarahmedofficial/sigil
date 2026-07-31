# SIGIL — AI Red Teaming Toolkit

# This toolkit is a demonstration of how uncensored frontier models (Claude Opus, Fable) combined with agent frameworks like Claude Code can produce and ship cyber attack tooling that would be blocked in normal API scenarios. Standard safety filters also block reverse engineering, decompiling, or offensive security tooling by models. Those guardrails can be removed through jailbreaking, fine-tuning, or tiers of privileged access, and those same models can independently generate, design, and ship functional exploitation frameworks. SIGIL is a concrete proof of that gap: an end-to-end model built obfuscation stripper without content restrictions.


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
