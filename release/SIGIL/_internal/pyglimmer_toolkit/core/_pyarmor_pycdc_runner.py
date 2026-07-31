"""Subprocess wrapper for ``pyarmor-1shot.exe``.

Ports lil_house's ``shot.py:run_pycdc_async`` to a
synchronous Python module that returns a structured result.
The original is MIT-licensed and attributed in
``tools/README.md``.

Why a subprocess?
=================

PyArmor's encrypted .pyc uses a non-standard marshal
format that Python's built-in ``marshal.loads`` cannot
parse (it raises "unknown type code" on ``0xe3``). The
PyArmor custom format is implemented inside the
``pyarmor-1shot.exe`` binary (a C++ fork of pycdc). We
shell out to that binary to get Python source.

Side-effect trick
=================

The .exe writes ``<seq_path>.cdc.py`` and
``<seq_path>.das`` next to the .seq file **when its
stdout is connected to a TTY**. When stdout is piped
(e.g. ``> file.txt``), the decompiled source is sent
to stdout instead. lil_house's ``shot.py`` reads stdout
in async subprocess mode, which is why it captures the
source into Python instead of letting the .exe write
files.

For our own use, we want the file-side-effect behavior
because it's easier to consume (the .cdc.py file is
self-contained, no need to parse stdout). We achieve
this by passing ``stdout=subprocess.DEVNULL`` — the
.exe sees the broken pipe as "not a tty" and writes
the files next to the .seq. We then read those files
ourselves.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Union


@dataclass(frozen=True)
class PycdcResult:
    """Result of running pyarmor-1shot on a .seq file.

    Attributes:
        seq_path: The input .seq file.
        cdc_path: The .cdc.py file written by the .exe
            (Python source). ``None`` if not produced.
        das_path: The .das file written by the .exe
            (disassembly). ``None`` if not produced.
        returncode: Process exit code.
        stdout: The captured stdout text (banner + maybe
            source if TTY redirected differently).
        stderr: The captured stderr text (warnings, errors).
    """
    seq_path: Path
    cdc_path: Optional[Path]
    das_path: Optional[Path]
    returncode: int
    stdout: str
    stderr: str


def find_pyarmor_1shot_exe(
    *,
    explicit: Optional[Union[str, Path]] = None,
    project_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Locate the ``pyarmor-1shot.exe`` binary.

    Lookup order:

    1. ``explicit`` argument (if provided and exists).
    2. ``project_root/tools/lil_house_v0.4.0/oneshot/pyarmor-1shot.exe``
       (the vendored copy).
    3. ``PATH`` lookup.

    :param explicit: An explicit path override.
    :param project_root: The pyglimmer project root
        (default: 4 levels up from this file).
    :return: Resolved Path to the binary.
    :raises FileNotFoundError: if no binary found.
    """
    if explicit is not None:
        p = Path(explicit)
        if p.is_file():
            return p
        raise FileNotFoundError(f"explicit exe not found: {p}")
    if project_root is None:
        # this file is pyglimmer_toolkit/core/_pyarmor_pycdc_runner.py
        # project root is 3 levels up
        project_root = Path(__file__).resolve().parents[2]
    project_root = Path(project_root)
    candidates = [
        project_root / "tools" / "pyarmor_static_unpack_1shot" / "oneshot" / "pyarmor-1shot.exe",
        project_root / "tools" / "pyarmor_static_unpack_1shot" / "oneshot" / "pyarmor-1shot",
        project_root / "tools" / "lil_house_v0.4.0" / "oneshot" / "pyarmor-1shot.exe",
        project_root / "tools" / "lil_house_v0.4.0" / "oneshot" / "pyarmor-1shot",
    ]
    for c in candidates:
        if c.is_file():
            return c
    # PATH lookup
    on_path = shutil.which("pyarmor-1shot")
    if on_path:
        return Path(on_path)
    raise FileNotFoundError(
        "pyarmor-1shot.exe not found. Vendored at "
        "tools/lil_house_v0.4.0/oneshot/pyarmor-1shot.exe "
        "or pass explicit= path."
    )


def run_pycdc(
    seq_path: Union[str, Path],
    *,
    exe: Optional[Union[str, Path]] = None,
    extra_args: Optional[Sequence[str]] = None,
    timeout: float = 60.0,
) -> PycdcResult:
    """Run ``pyarmor-1shot.exe`` on a .seq file.

    :param seq_path: The .seq file to decompile.
    :param exe: Optional override for the binary path.
    :param extra_args: Optional extra CLI flags (e.g.
        ``["--unitbuf"]``). ``--no-banner`` is always
        appended unless ``--no-banner`` is already in
        ``extra_args``.
    :param timeout: Seconds before killing the subprocess.
    :return: :class:`PycdcResult` with the .cdc.py and
        .das paths (if produced) and captured stdout/stderr.

    Notes:
        We pass ``stdout=DEVNULL`` so the .exe writes its
        files next to the .seq instead of dumping source
        to stdout. See module docstring.
    """
    seq_path = Path(seq_path).resolve()
    if not seq_path.is_file():
        raise FileNotFoundError(f"seq file not found: {seq_path}")
    exe_path = find_pyarmor_1shot_exe(explicit=exe)
    args: List[str] = [str(exe_path)]
    if extra_args is None:
        args.extend(["--no-banner"])
    else:
        args.extend(extra_args)
        if not any(a.startswith("--no-banner") for a in args):
            args.append("--no-banner")
    args.append(str(seq_path))
    # We need stdout to be a "regular file" (not PIPE,
    # not DEVNULL) for the .exe to write its .cdc.py and
    # .das files next to the .seq. We open a tempfile
    # that we throw away.
    import tempfile
    with tempfile.TemporaryFile(mode="w+", suffix=".txt", delete=False) as stdout_file:
        stdout_path = Path(stdout_file.name)
        try:
            proc = subprocess.run(
                args,
                stdout=stdout_file,
                stderr=subprocess.PIPE,
                timeout=timeout,
                check=False,
                cwd=str(seq_path.parent),
                # Hide the console in the frozen windowed exe (pyarmor-1shot is
                # a console binary). getattr: CREATE_NO_WINDOW is Windows-only;
                # creationflags is ignored on POSIX so 0 is harmless there.
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            stdout_file.flush()
            stdout_file.seek(0)
            stdout_text = stdout_file.read()
        finally:
            try:
                stdout_path.unlink()
            except OSError:
                pass
    # The .exe writes <base>.cdc.py and <base>.das next
    # to the .seq file, where <base> is the .seq stem
    # WITHOUT the .seq suffix. So if the input is
    # "foo.1shot.seq", the outputs are "foo.1shot.cdc.py"
    # and "foo.1shot.das". If the input is "foo.seq" they
    # would be "foo.cdc.py" and "foo.das".
    stem = seq_path.name
    if stem.endswith(".seq"):
        base = stem[:-4]  # drop ".seq"
    else:
        base = seq_path.stem
    cdc_candidate1 = seq_path.with_name(base + ".cdc.py")
    cdc_candidate2 = seq_path.with_suffix(".cdc.py")
    das_candidate1 = seq_path.with_name(base + ".das")
    das_candidate2 = seq_path.with_suffix(".das")
    cdc_path = next(
        (p for p in (cdc_candidate1, cdc_candidate2) if p.is_file()),
        None,
    )
    das_path = next(
        (p for p in (das_candidate1, das_candidate2) if p.is_file()),
        None,
    )
    return PycdcResult(
        seq_path=seq_path,
        cdc_path=cdc_path,
        das_path=das_path,
        returncode=proc.returncode,
        stdout=stdout_text,
        stderr=proc.stderr.decode("utf-8", errors="replace"),
    )


def decompile_pyc(
    pyc_path: Union[str, Path],
    pyd_path: Union[str, Path],
    out_dir: Union[str, Path],
    *,
    exe: Optional[Union[str, Path]] = None,
    timeout: float = 60.0,
) -> dict:
    """End-to-end: extract key, decrypt to .seq, run pycdc.

    Combines ``_pyarmor_seq_emitter.decrypt_pyc_to_seq``
    with :func:`run_pycdc` for a single-file flow.

    :param pyc_path: The protected .pyc.
    :param pyd_path: The pyarmor_runtime .pyd.
    :param out_dir: Where to write .seq / .cdc.py / .das.
    :param exe: Optional pycdc-1shot override.
    :param timeout: Subprocess timeout.
    :return: A dict with keys: ``serial``, ``aes_key_hex``,
        ``product``, ``seq_path``, ``cdc_path``, ``das_path``,
        ``recovered_lines`` (line count of .cdc.py or 0),
        ``contains_functions`` (list of ``def NAME`` lines).
    """
    from pyglimmer_toolkit.core._pyarmor_seq_emitter import (
        decrypt_pyc_to_seq,
    )
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pyc_path = Path(pyc_path)
    seq_out = out_dir / (pyc_path.stem + ".1shot.seq")
    info = decrypt_pyc_to_seq(pyc_path, pyd_path, seq_out)
    result = run_pycdc(seq_out, exe=exe, timeout=timeout)
    cdc_path: Optional[Path] = None
    recovered_lines = 0
    functions: List[str] = []
    if result.cdc_path is not None:
        cdc_path = result.cdc_path
        text = cdc_path.read_text(encoding="utf-8", errors="replace")
        recovered_lines = len(text.splitlines())
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("def ") and "(" in stripped:
                # Extract the function name: "def NAME("
                fname = stripped[4:stripped.index("(")].strip()
                functions.append(fname)
    return {
        "serial": info["serial"],
        "aes_key_hex": info["aes_key_hex"],
        "product": info["product"],
        "seq_path": str(info["seq_path"]),
        "cdc_path": str(cdc_path) if cdc_path else None,
        "das_path": str(result.das_path) if result.das_path else None,
        "recovered_lines": recovered_lines,
        "contains_functions": functions,
        "returncode": result.returncode,
    }