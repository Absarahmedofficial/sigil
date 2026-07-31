"""Single-pillar pipeline orchestrator (v1 cut-scope).

The v1 pipeline auto-detects the target type and routes to the GenericPythonStripper:

    - PyInstaller bundle (MAGIC + 'MEI\\014\\013\\012\\013\\016') -> extract -> unwrap -> decompile
    - .pyc bytecode (.pyc magic number)                            -> decompile (skip unwrap if no obfuscation detected)
    - .py source                                                    -> run through unwrap only (no decompile needed)

The .NET and PyArmor pillars were dropped from v1 per `05_ADVERSARIAL_REVIEW.md`
and live in v2 backlog.

Implementation status: STUB. The real implementation will:
    1. Read the first 4KB of the target.
    2. Match magic bytes / header patterns against a routing table.
    3. Construct the GenericPythonStripper with the right config.
    4. Run the pipeline; persist state to `.pyglimmer_cache/<sha>/state.json`.
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Callable, Optional

from pydantic import BaseModel, Field
from rich.console import Console
from rich.panel import Panel

from pyglimmer_toolkit.utils.hashing import sha256_of_file

console = Console(stderr=True)

ProgressCallback = Callable[[float, str], None]


class TargetKind(str, Enum):
    """Detected target file kinds."""

    PY_SOURCE = "py_source"  # Plain .py
    PYC_BYTECODE = "pyc_bytecode"  # Compiled .pyc
    PYINSTALLER_BUNDLE = "pyinstaller_bundle"  # Frozen PyInstaller .exe
    PYARMOR_PROTECTED = "pyarmor_protected"  # PyArmor obfuscated
    UNKNOWN = "unknown"


class PipelineRunResult(BaseModel):
    """Result of a single-pillar pipeline run."""

    success: bool
    target_sha256: str
    target_kind: TargetKind
    stripper_result: Optional["object"] = None  # Forward ref to avoid circular import; populated when wired up
    notes: list[str] = Field(default_factory=list)
    duration_seconds: float = 0.0
    # Real per-stage timings (time.perf_counter seconds). Populated by Pipeline.run.
    stage_timings: dict[str, float] = Field(default_factory=dict)

    def summary_panel(self):
        """Render the pipeline outcome as a Rich panel."""
        mark = "[green]OK[/green]" if self.success else "[red]FAIL[/red]"
        body = (
            f"target_sha256: {self.target_sha256[:16]}...\n"
            f"target_kind:   {self.target_kind.value}\n"
            f"result:        {mark}\n"
        )
        if self.notes:
            body += "\n" + "\n".join(f"  - {n}" for n in self.notes)
        if self.stage_timings:
            body += "\n  timings (perf_counter):\n" + "\n".join(
                f"    {k}: {v:.2f}s" for k, v in self.stage_timings.items()
            )
        return Panel(body, title="Pipeline Run", border_style="green" if self.success else "red")


class Pipeline:
    """Single-pillar pipeline orchestrator (v1).

    Auto-detects target kind, constructs a GenericPythonStripper with the
    appropriate config, and runs it. The decompiler (pycdc / pylingual) is
    invoked as a subprocess — never imported as a Python module — to keep
    license posture clean (see 04_LEGAL_AND_SAFETY.md).

    Implementation status: STUB. The detect() method does a real sniff; the
    run() method returns a placeholder until the stripper stages are wired up.
    """

    def __init__(self, target: Path, out_dir: Path) -> None:
        self._target = target
        self._out_dir = out_dir

    def detect(self) -> TargetKind:
        """Sniff the target's first bytes to determine its kind.

        Checks suffix first for .py/.pyc/.pyo, then reads head bytes
        for magic-byte detection of PyArmor, PyInstaller, etc.
        """
        if not self._target.exists():
            raise FileNotFoundError(f"Target does not exist: {self._target}")

        suffix = self._target.suffix.lower()
        if suffix == ".py":
            return TargetKind.PY_SOURCE

        # Read head bytes for magic-byte detection
        with self._target.open("rb") as f:
            head = f.read(64)

        # Check for PyArmor markers first (most specific)
        if b"__pyarmor__" in head or b"pytransform" in head:
            return TargetKind.PYARMOR_PROTECTED

        # Check PyInstaller bundle (MEI cookie is always at end of file)
        if b"MEI\014\013\012\013\016" in head:
            return TargetKind.PYINSTALLER_BUNDLE

        # Suffix-based fallbacks
        if suffix in {".pyc", ".pyo"}:
            return TargetKind.PYC_BYTECODE

        # Deep scan: PyArmor markers can be buried in PE overlays (>64 bytes in).
        # Also scan tail for PyInstaller cookie (at end of file).
        try:
            size = self._target.stat().st_size
            if size > 64:
                scan = min(512 * 1024, size)
                with self._target.open("rb") as f:
                    chunk = f.read(scan)
                if b"__pyarmor__" in chunk or b"pytransform" in chunk:
                    return TargetKind.PYARMOR_PROTECTED
                tail_sz = min(8192, size)
                with self._target.open("rb") as f:
                    f.seek(-tail_sz, 2)
                    tail = f.read(tail_sz)
                if b"MEI\014\013\012\013\016" in tail:
                    return TargetKind.PYINSTALLER_BUNDLE
        except OSError:
            pass

        return TargetKind.UNKNOWN

    def run(self, on_progress: ProgressCallback) -> PipelineRunResult:
        """Run the single-pillar pipeline.

        Detects target kind and dispatches to the appropriate handler:
            - PYARMOR_PROTECTED -> PyArmorUnpacker (Lil-House subprocess)
            - PYINSTALLER_BUNDLE -> GenericPythonStripper
            - PYC_BYTECODE / PY_SOURCE -> GenericPythonStripper
        """
        import time
        if not self._target.exists():
            raise FileNotFoundError(f"Target does not exist: {self._target}")

        target_hash = sha256_of_file(self._target)
        timings: dict[str, float] = {}

        _t = time.perf_counter()
        kind = self.detect()
        timings["detect"] = time.perf_counter() - _t
        started = time.time()

        
        # ── Early exit for clean files ──────────────────────────────
        # If the target is a .py file and shows no obfuscation, skip the
        # expensive unpack/strip/beautify stages. detect already ran above
        # (and was timed into `timings`), so preserve that measurement and
        # record the skip marker rather than replacing the whole dict —
        # otherwise the benchmark instrumentation loses the detect timing.
        try:
            from pyglimmer_toolkit.core.is_obfuscated import is_obfuscated_file
            if kind == TargetKind.PY_SOURCE:
                is_ob, reason = is_obfuscated_file(self._target)
                if not is_ob:
                    timings["skip"] = 0.0
                    return PipelineRunResult(
                        success=True,
                        target_sha256=target_hash,
                        target_kind=kind,
                        notes=[f"Clean file skipped ({reason})", "No obfuscation detected"],
                        duration_seconds=time.time() - started,
                        stage_timings=timings,
                    )
        except ImportError:
            pass  # is_obfuscated not available; continue normally

# Dispatch based on detected kind
        if kind == TargetKind.PYARMOR_PROTECTED:
            # PyArmor path: use Lil-House via PyArmorUnpacker
            from pyglimmer_toolkit.core.pyarmor_unpacker import (
                PyArmorUnpacker, PyArmorConfig,
            )
            config = PyArmorConfig(target=self._target, out_dir=self._out_dir)
            unpacker = PyArmorUnpacker(config)
            _t = time.perf_counter()
            # unpack() runs v12 + its own BEAUTIFY pass (so the GUI, which calls the
            # unpacker directly, gets beautified output). No second beautify here.
            result = unpacker.unpack(on_progress=on_progress)
            timings["unpack"] = time.perf_counter() - _t

            return PipelineRunResult(
                success=result.success,
                target_sha256=target_hash,
                target_kind=kind,
                notes=[
                    f"PyArmor unpacker: {'success' if result.success else 'failed'}",
                    f"Exit code: {result.exit_code}",
                    f"Files recovered: {len(result.unpacked_files)}",
                    *(result.error_message.splitlines() if result.error_message else []),
                ],
                duration_seconds=time.time() - started,
                stage_timings=timings,
            )

        # Default: generic Python stripper for PyInstaller, bytecode, source
        from pyglimmer_toolkit.core.generic_python_stripper import (
            GenericPythonStripper, StripperConfig,
        )
        cfg = StripperConfig(
            target=self._target,
            out_dir=self._out_dir,
            allow_dis_fallback=False,
        )
        stripper = GenericPythonStripper(cfg)
        _t = time.perf_counter()
        stripper_result = stripper.run_pipeline(on_progress=on_progress)
        timings["strip"] = time.perf_counter() - _t

        # BEAUTIFY stage — rename _var_var_N in decompiled .py
        _t = time.perf_counter()
        beautified = beautify_directory(self._out_dir, log=lambda m: on_progress(0.95, m))
        timings["beautify"] = time.perf_counter() - _t

        return PipelineRunResult(
            success=stripper_result.success,
            target_sha256=target_hash,
            target_kind=kind,
            stripper_result=stripper_result,
            duration_seconds=time.time() - started,
            notes=[f"delegated to GenericPythonStripper ({kind.value})",
                   f"Beautified: {beautified} file(s)"],
            stage_timings=timings,
        )


def beautify_directory(root, *, log: "Callable[[str], None] | None" = None) -> int:
    """BEAUTIFY stage: rename ``_var_var_N`` placeholders in every ``.py``/``.cdc.py``
    under ``root``.

    Wraps :func:`pyglimmer_toolkit.core._name_recovery.beautify_source` (an AST
    classifier with a regex fallback — never raises). Returns the number of files
    actually rewritten. Files without ``_var_var_`` are read once and skipped.
    Pure-Python; safe to call on any tree.
    """
    from pyglimmer_toolkit.core._name_recovery import beautify_source

    root = Path(root)
    if not root.is_dir():
        return 0
    n = 0
    for p in root.rglob("*.py"):
        try:
            src = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "_var_var_" not in src:
            continue  # fast skip — nothing to rename
        try:
            new = beautify_source(src)
        except Exception:  # noqa: BLE001  -- never raises, but be safe
            continue
        if new != src:
            try:
                p.write_text(new, encoding="utf-8")
                n += 1
                if log is not None:
                    log(f"beautify: renamed _var_var_N in {p.name}")
            except OSError:
                pass
    return n
