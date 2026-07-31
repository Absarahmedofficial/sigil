"""PyArmor unpacker — DEFERRED TO v2.

This module is preserved as a v2 seed, not exposed in v1. Per
`05_ADVERSARIAL_REVIEW.md` section 4.3, the PyArmor pillar was dropped from v1
because:

  - Lil-House/Pyarmor-Static-Unpack-1shot v0.4.0 supports PyArmor 8.0-9.2.5
    and is being rewritten, with v1.0.0 expected in 2027. When that lands,
    any tool wrapping the existing unpacker is dead code.
  - DMCA Section 1201 trafficking risk is real for the Lil-House binary;
    the safe move is user-supplied `--binary` and an explicit
    pre-PyPI-release lawyer review.

If/when this is revived for v2, the implementation is:
    Detection pass (we run this; static AST/file-pattern analysis)
        |
        v
    Pre-flight gate (we refuse early if version / mode is unsupported)
        |
        v
    Subprocess invocation of Pyarmor-Static-Unpack-1shot (user-supplied binary)
        |
        v
    Re-detection integrity check (sanity-check the output before claiming success)

References (see 03_FEATURE_FEASIBILITY.md -> PyArmor Specialist Deep-Dive):
    https://github.com/Lil-House/Pyarmor-Static-Unpack-1shot
    https://github.com/yoruak1/PyGlimmer (vendored Pyarmor-Static-Unpack-1shot fork)
    https://pyarmor.readthedocs.io/en/latest/
"""

from __future__ import annotations

__all__: list[str] = []  # Nothing exported in v1.

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

from pydantic import BaseModel, Field
from rich.console import Console
from rich.table import Table

# Local imports
from pyglimmer_toolkit.utils.hashing import sha256_of_file

console = Console(stderr=True)

ProgressCallback = Callable[[float, str], None]


class PyArmorVersion(str, Enum):
    """Detected PyArmor versions we know how to handle."""

    V6 = "6.x"
    V7 = "7.x"
    V8 = "8.x"
    V9_0 = "9.0"
    V9_1 = "9.1"
    V9_2 = "9.2.x"
    V9_3_PLUS = "9.3+"  # Unsupported — flagged, refused
    UNKNOWN = "unknown"


class PyArmorMode(str, Enum):
    """Detected protection modes."""

    PLAIN = "plain"
    RFT = "rft"  # Rename Functions and Transform
    BCC = "bcc"  # Mixed Python + C — UNSUPPORTED in v1
    RESTRICT = "restrict"  # Anti-debug — UNSUPPORTED in v1
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class PyArmorConfig:
    """Inputs to a PyArmor unpack job."""

    target: Path
    out_dir: Path
    # Future: timeout_seconds, llm_assist, dry_run, ...


class DetectionReport(BaseModel):
    """Result of running PyArmor detection on a target."""

    is_pyarmor: bool
    version: PyArmorVersion = PyArmorVersion.UNKNOWN
    mode: PyArmorMode = PyArmorMode.UNKNOWN
    target_sha256: str
    target_size_bytes: int
    detection_notes: list[str] = Field(default_factory=list)

    @property
    def is_unsupported_version(self) -> bool:
        """True if the detected version is one we explicitly do not support."""
        return self.version in {PyArmorVersion.V6, PyArmorVersion.V7, PyArmorVersion.V9_3_PLUS}

    @property
    def is_unsupported_mode(self) -> bool:
        """True if the detected mode (BCC, restrict) is one we do not support."""
        return self.mode in {PyArmorMode.BCC, PyArmorMode.RESTRICT}

    def summary_table(self) -> Table:
        """Render the detection report as a Rich table for CLI output."""
        table = Table(title="PyArmor Detection", show_header=True, header_style="bold cyan")
        table.add_column("Field", style="cyan")
        table.add_column("Value")
        table.add_row("is_pyarmor", str(self.is_pyarmor))
        table.add_row("version", self.version.value)
        table.add_row("mode", self.mode.value)
        table.add_row("target_sha256", self.target_sha256)
        table.add_row("target_size_bytes", str(self.target_size_bytes))
        if self.detection_notes:
            table.add_row("notes", "\n".join(self.detection_notes))
        return table


def _extract_pyinstaller(target: Path, work_dir: Path) -> Path | None:
    """Extract a PyInstaller ``.exe`` so ``shot.py`` can find ``pyarmor_runtime``.

    Uses the bundled ``pyinstxtractor.py``.  Returns the path to the extracted
    directory on success, or ``None`` on failure.
    """
    from pyglimmer_toolkit.core.extract import find_pyinstxtractor, extract_pyinstaller

    extractor = find_pyinstxtractor(user_path=None)
    if extractor is None:
        return None

    notes: list[str] = []
    extracted, _ = extract_pyinstaller(target, work_dir, extractor, notes)
    return extracted


class UnpackResult(BaseModel):
    """Result of an unpack attempt."""

    success: bool
    exit_code: int = 0  # 0 ok, 2 unpacker-error, 3 unsupported-version, 4 integrity-failed
    target_sha256: str
    out_dir: Path
    unpacked_files: list[Path] = Field(default_factory=list)
    error_message: Optional[str] = None
    duration_seconds: float = 0.0

    def summary_panel(self):
        """Render a Rich panel summarizing the unpack outcome."""
        from rich.panel import Panel

        if self.success:
            body = (
                f"[green]Unpacked {len(self.unpacked_files)} file(s)[/green]\n"
                f"Output: {self.out_dir}\n"
                f"Duration: {self.duration_seconds:.2f}s"
            )
        else:
            body = (
                f"[red]Unpack failed (exit {self.exit_code})[/red]\n"
                f"Reason: {self.error_message or 'unknown'}"
            )
        return Panel(body, title="PyArmor Unpack", border_style="green" if self.success else "red")


class PyArmorUnpacker:
    """Orchestrates detection + unpack of a PyArmor-protected script.

    When the target is a ``.exe`` (PyInstaller bundle that happens to embed
    PyArmor-protected Python), the unpacker first runs ``pyinstxtractor.py``
    to lay bare the ``pyarmor_runtime`` and ``.pyc`` files, then passes the
    extracted directory to ``shot.py`` so it can auto-discover the runtime
    key instead of requiring a manual ``-r`` flag.

    Implementation status: STUB. The detection method here does the actual work
    (it's cheap and runs in-process). The unpack method must be implemented by
    wrapping Lil-House/Pyarmor-Static-Unpack-1shot.
    """

    def __init__(self, config: PyArmorConfig) -> None:
        self._config = config

    def detect(self) -> DetectionReport:
        """Run the static detection pass.

        Detects (best-effort, by file content patterns):
            - `pyarmor_runtime` / `__pyarmor__` / `pytransform` imports
            - The version-marker strings embedded in PyArmor's native shim
            - The mode markers (RFT, BCC, restrict) where present
        """
        target = self._config.target
        if not target.exists():
            raise FileNotFoundError(f"Target does not exist: {target}")

        target_hash = sha256_of_file(target)
        size = target.stat().st_size
        notes: list[str] = []

        # Read first 4KB for pattern detection
        with target.open("rb") as f:
            head = f.read(4096)

        # Check for PyArmor markers
        is_pyarmor = b"__pyarmor__" in head or b"pytransform" in head

        if not is_pyarmor:
            # Deep scan: PyArmor markers can be buried >4KB into PE executables
            try:
                scan_sz = min(512 * 1024, size)
                with target.open("rb") as f:
                    chunk = f.read(scan_sz)
                is_pyarmor = b"__pyarmor__" in chunk or b"pytransform" in chunk
                if is_pyarmor:
                    notes.append("Found PyArmor marker via deep scan")
            except OSError:
                pass

        if not is_pyarmor:
            return DetectionReport(
                is_pyarmor=False,
                version=PyArmorVersion.UNKNOWN,
                mode=PyArmorMode.UNKNOWN,
                target_sha256=target_hash,
                target_size_bytes=size,
                detection_notes=["No PyArmor markers found in 4KB (deep scan skipped or found nothing)"],
            )

        # Detect version from markers
        version = PyArmorVersion.UNKNOWN
        if b"pyarmor_runtime" in head:
            version = PyArmorVersion.V7
            notes.append("Found pyarmor_runtime marker (V7+)")
        elif b"PYARMOR" in head[:100]:
            version = PyArmorVersion.V6
            notes.append("Found PYARMOR marker (V6)")

        # Detect mode
        mode = PyArmorMode.UNKNOWN
        if b"restrict" in head.lower():
            mode = PyArmorMode.RESTRICT
            notes.append("Detected RESTRICT mode (anti-debug)")
        elif b"BCC" in head or b"bcc" in head.lower():
            mode = PyArmorMode.BCC
            notes.append("Detected BCC mode (native extensions - cannot decompile)")

        return DetectionReport(
            is_pyarmor=True,
            version=version,
            mode=mode,
            target_sha256=target_hash,
            target_size_bytes=size,
            detection_notes=notes,
            is_unsupported_version=(version == PyArmorVersion.UNKNOWN),
            is_unsupported_mode=(mode in {PyArmorMode.BCC, PyArmorMode.RESTRICT}),
        )

    def unpack(self, on_progress: ProgressCallback) -> UnpackResult:
        """Unpack the target using Lil-House Pyarmor-Static-Unpack-1shot.

        Flow:
            1. Run detection first.
            2. If BCC mode -> return early (can't decompile).
            3. If target is a .exe (PyInstaller bundle containing PyArmor),
               extract it first with pyinstxtractor, then run shot.py on
               the extracted directory so it can auto-discover pyarmor_runtime.
            4. Locate Lil-House tool in tools/pyarmor_static_unpack_1shot/.
            5. Run Lil-House as subprocess with timeout.
            6. Collect recovered .cdc.py files.
            7. Return UnpackResult with file list.
        """
        import shutil
        import subprocess
        import sys
        import time

        started = time.time()
        target = self._config.target
        out_dir = self._config.out_dir

        # Detection pass
        on_progress(0.0, "pyarmor: detecting version/mode")
        detection = self.detect()

        if not detection.is_pyarmor:
            return UnpackResult(
                success=False,
                exit_code=1,
                target_sha256=detection.target_sha256,
                out_dir=out_dir,
                error_message="Not a PyArmor-protected file",
                duration_seconds=time.time() - started,
            )

        if detection.is_unsupported_mode:
            return UnpackResult(
                success=False,
                exit_code=3,
                target_sha256=detection.target_sha256,
                out_dir=out_dir,
                error_message=f"BCC mode detected - contains native extensions, cannot decompile",
                duration_seconds=time.time() - started,
            )

        # Locate Lil-House tool
        on_progress(0.1, "pyarmor: locating Lil-House tool")
        here = Path(__file__).parent.parent.parent
        lil_house_shot = here / "tools" / "pyarmor_static_unpack_1shot" / "oneshot" / "shot.py"

        if not lil_house_shot.exists():
            return UnpackResult(
                success=False,
                exit_code=2,
                target_sha256=detection.target_sha256,
                out_dir=out_dir,
                error_message=f"Lil-House tool not found at {lil_house_shot}",
                duration_seconds=time.time() - started,
            )

        # If target is a .exe, extract it first so shot.py can find pyarmor_runtime
        work_dir: Path | None = None
        shot_target: Path
        if target.suffix.lower() == ".exe":
            on_progress(0.15, "pyarmor: extracting PyInstaller bundle")
            work_dir = out_dir / "pyarmor_work"
            if work_dir.exists():
                shutil.rmtree(work_dir, ignore_errors=True)
            work_dir.mkdir(parents=True, exist_ok=True)

            extracted = _extract_pyinstaller(target, work_dir)
            if extracted is None:
                return UnpackResult(
                    success=False,
                    exit_code=5,
                    target_sha256=detection.target_sha256,
                    out_dir=out_dir,
                    error_message="Failed to extract PyInstaller bundle. "
                                   "Ensure pyinstxtractor.py is available in tools/.",
                    duration_seconds=time.time() - started,
                )
            shot_target = extracted
        else:
            # Non-.exe: use target directly (directory or single file)
            if target.is_file():
                work_dir = out_dir / "pyarmor_work"
                work_dir.mkdir(parents=True, exist_ok=True)
                shot_target = work_dir / "input"
                shot_target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, shot_target / target.name)
            else:
                shot_target = target

        # --- v12 path: AES-key-based per-.pyc decrypt ----------------------
        # Handles targets shot.py can't (e.g. FarmReel: its runtime serial
        # 011887 isn't in shot.py's scan table -> KeyError). v12 extracts the
        # AES key straight from the pyarmor_runtime .pyd and AES-CTR-decrypts
        # each protected .pyc offline, then runs pyarmor-1shot.exe.
        try:
            v12_pyd = _find_runtime_pyd(shot_target)
            if v12_pyd is None and target.suffix.lower() == ".exe":
                # One-dir bundles (FarmReel) keep the .pyd in a sibling _internal/,
                # NOT in the .exe's CArchive.
                v12_pyd = _find_runtime_pyd_in_sibling(target)
            if v12_pyd is not None:
                on_progress(0.18, f"pyarmor: v12 runtime key -> {v12_pyd.name}")
                v12_out = out_dir / "unpacked"
                v12_recovered = unpack_pyarmor_bundle_v2(
                    shot_target, v12_pyd, v12_out, on_progress=on_progress,
                )
                if v12_recovered:
                    # BEAUTIFY stage — rename _var_var_N in recovered .cdc.py (lazy
                    # import to avoid a pipeline<->unpacker circular import).
                    try:
                        from pyglimmer_toolkit.core.pipeline import beautify_directory
                        beautify_directory(v12_out, log=lambda m: on_progress(0.9, m))
                    except Exception:  # noqa: BLE001
                        pass
                    return UnpackResult(
                        success=True,
                        exit_code=0,
                        target_sha256=detection.target_sha256,
                        out_dir=v12_out,
                        unpacked_files=v12_recovered,
                        error_message=None,
                        duration_seconds=time.time() - started,
                    )
                on_progress(0.85, "pyarmor: v12 recovered 0; falling back to shot.py")
        except Exception as e:  # noqa: BLE001
            on_progress(0.85, f"pyarmor: v12 unavailable ({type(e).__name__}); falling back to shot.py")

        on_progress(0.2, "pyarmor: running Lil-House")

        # Build command — shot.py auto-discovers pyarmor_runtime from directory
        cmd = [
            sys.executable,
            str(lil_house_shot),
            "-o", str(out_dir / "unpacked"),
            "--no-banner",
            str(shot_target),
        ]

        # Run subprocess
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=300,
            )
        except subprocess.TimeoutExpired:
            return UnpackResult(
                success=False,
                exit_code=4,
                target_sha256=detection.target_sha256,
                out_dir=out_dir,
                error_message="Lil-House timed out after 300 seconds",
                duration_seconds=time.time() - started,
            )
        except FileNotFoundError as e:
            return UnpackResult(
                success=False,
                exit_code=5,
                target_sha256=detection.target_sha256,
                out_dir=out_dir,
                error_message=f"Failed to launch Lil-House: {e}",
                duration_seconds=time.time() - started,
            )

        on_progress(0.9, "pyarmor: processing results")

        # Collect recovered files
        unpacked_dir = out_dir / "unpacked"
        recovered_files: list[Path] = []
        if unpacked_dir.exists():
            recovered_files = sorted(unpacked_dir.rglob("*.cdc.py"))

        success = len(recovered_files) > 0
        notes_list = [
            f"Lil-House exit code: {result.returncode}",
            f"Files found: {len(recovered_files)}",
        ]
        if result.stdout:
            notes_list.append(f"stdout lines: {len(result.stdout.splitlines())}")
        if result.stderr:
            notes_list.append(f"stderr lines: {len(result.stderr.splitlines())}")

        return UnpackResult(
            success=success,
            exit_code=result.returncode,
            target_sha256=detection.target_sha256,
            out_dir=unpacked_dir,
            unpacked_files=recovered_files,
            error_message=None if success else result.stderr[:500] if result.stderr else "Unknown error",
            duration_seconds=time.time() - started,
        )


# ============================================================================
# v12 — AES-key-based PyArmor unpack (handles targets shot.py can't, e.g. FarmReel)
# ============================================================================

@dataclass(frozen=True)
class V2UnpackRequest:
    """One protected .pyc + its pyarmor_runtime .pyd -> .cdc.py."""

    source: Path
    pyd_path: Optional[Path] = None
    out_dir: Optional[Path] = None
    timeout_seconds: int = 120


@dataclass(frozen=True)
class V2UnpackResult:
    success: bool
    serial: Optional[str] = None
    product: Optional[str] = None
    aes_key_hex: Optional[str] = None
    seq_path: Optional[Path] = None
    cdc_path: Optional[Path] = None
    das_path: Optional[Path] = None
    recovered_lines: int = 0
    contains_functions: tuple = ()
    error: Optional[str] = None
    exit_code: int = 0


def unpack_pyarmor_v2(req: "V2UnpackRequest") -> "V2UnpackResult":
    """v12 body-recovery: AES key from .pyd -> decrypt .pyc -> pyarmor-1shot.exe.

    Never raises; all failures become a structured V2UnpackResult.
    """
    from pyglimmer_toolkit.core._pyarmor_pycdc_runner import decompile_pyc

    source = Path(req.source)
    pyd = Path(req.pyd_path) if req.pyd_path else None
    out_dir = Path(req.out_dir) if req.out_dir else source.parent / "_v12_recovered"
    if not source.is_file():
        return V2UnpackResult(success=False, exit_code=1, error=f"source not found: {source}")
    if pyd is None or not pyd.is_file():
        return V2UnpackResult(success=False, exit_code=2, error=f"pyd not found: {pyd}")
    try:
        info = decompile_pyc(pyc_path=source, pyd_path=pyd, out_dir=out_dir,
                             timeout=float(req.timeout_seconds))
    except Exception as e:  # noqa: BLE001
        return V2UnpackResult(success=False, exit_code=3, error=f"{type(e).__name__}: {e}")
    success = info.get("cdc_path") is not None and info.get("recovered_lines", 0) >= 1
    return V2UnpackResult(
        success=success, serial=info.get("serial"), product=info.get("product"),
        aes_key_hex=info.get("aes_key_hex"),
        seq_path=Path(info["seq_path"]) if info.get("seq_path") else None,
        cdc_path=Path(info["cdc_path"]) if info.get("cdc_path") else None,
        das_path=Path(info["das_path"]) if info.get("das_path") else None,
        recovered_lines=info.get("recovered_lines", 0),
        contains_functions=tuple(info.get("contains_functions", [])),
        exit_code=info.get("returncode", 0),
    )


def _find_runtime_pyd(start_dir: Path) -> Optional[Path]:
    """Find pyarmor_runtime_*/pyarmor_runtime.{pyd,so,dylib} under start_dir."""
    start_dir = Path(start_dir)
    if not start_dir.is_dir():
        return None
    for d in start_dir.rglob("pyarmor_runtime_*"):
        if not d.is_dir():
            continue
        for ext in ("*.pyd", "*.so", "*.dylib"):
            hits = list(d.glob(ext))
            if hits:
                return hits[0]
    return None


def _find_runtime_pyd_in_sibling(target_exe: Path) -> Optional[Path]:
    """One-dir PyInstaller bundles keep the runtime .pyd in a sibling _internal/
    (or the exe's own dir), NOT in the .exe's CArchive. Look there."""
    parent = Path(target_exe).resolve().parent
    for sub in (parent / "_internal", parent):
        if sub.is_dir():
            pyd = _find_runtime_pyd(sub)
            if pyd:
                return pyd
    return None


def unpack_pyarmor_bundle_v2(
    extracted_dir: Path,
    pyd_path: Path,
    out_dir: Path,
    *,
    on_progress: ProgressCallback | None = None,
    timeout_per_pyc: float = 120.0,
    max_pyc: int = 0,
) -> list:
    """v12-unpack every PyArmor-protected .pyc in extracted_dir using pyd_path.

    Walks extracted_dir for .pyc that contain a PY0 block, runs unpack_pyarmor_v2
    on each. Returns the list of recovered .cdc.py paths. Never raises.
    """
    from pyglimmer_toolkit.core._pyarmor_seq_emitter import find_py0_blocks

    extracted_dir = Path(extracted_dir)
    pyd_path = Path(pyd_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    pycs: list[Path] = []
    for p in extracted_dir.rglob("*.pyc"):
        try:
            if find_py0_blocks(p.read_bytes()):
                pycs.append(p)
        except OSError:
            continue
    if max_pyc:
        pycs = pycs[:max_pyc]
    if on_progress:
        on_progress(0.2, f"v12: {len(pycs)} protected .pyc, runtime={pyd_path.name}")

    recovered: list[Path] = []
    for i, pyc in enumerate(pycs):
        frac = 0.2 + 0.7 * (i + 1) / max(len(pycs), 1)
        rel = pyc.relative_to(extracted_dir)
        per_out = out_dir / rel.parent
        try:
            res = unpack_pyarmor_v2(V2UnpackRequest(
                source=pyc, pyd_path=pyd_path, out_dir=per_out,
                timeout_seconds=int(timeout_per_pyc),
            ))
            if res.success and res.cdc_path:
                recovered.append(Path(res.cdc_path))
                if on_progress:
                    on_progress(frac, f"v12: {rel.name} -> {Path(res.cdc_path).name} ({res.recovered_lines} lines)")
            elif on_progress:
                on_progress(frac, f"v12: {rel.name} skipped ({res.error})")
        except Exception as e:  # noqa: BLE001
            if on_progress:
                on_progress(frac, f"v12: {rel.name} error {type(e).__name__}")
    return recovered
