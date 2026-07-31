"""Generic Python obfuscation stripper.

The single v1 pillar of pyglimmer-stripper. See `05_ADVERSARIAL_REVIEW.md` for
why the .NET sidecar and PyArmor wrap were dropped from v1.

Pipeline:
    0. Raw target (.py, .pyc, or PyInstaller bundle)
    1. Extract (PyInstaller -> folder of .pyc; .pyc -> readable bytes; .py -> text)
    2. Unwrap (base64/marshal/lambda layers removed iteratively until AST-parseable)
    3. Decompile (route to pycdc for <=3.10, pylingual for >=3.11)
    4. LLM cleanup (optional; Ollama default, Anthropic/OpenAI opt-in)

The LLM cleanup pass is the genuine differentiator — no public stable tool ships
this as of 2026-06-17 (see 06_VERIFIED_FACTS.md, F-15).

Architecture:
    - State machine: extract -> unwrap -> decompile -> (optional) llm_cleanup
    - Resumable: per-target `.pyglimmer_cache/<sha>/state.json` survives crashes
    - Cross-platform: pure Python orchestration, subprocess CLI invocations
    - Subprocess-only decompiler integration (avoid module-import license entanglement)

References:
    https://github.com/syssec-utd/pylingual
    https://github.com/zrax/pycdc
    https://github.com/extremecoders-re/pyinstxtractor
"""

from __future__ import annotations

import functools
import shutil
import sys
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

from pydantic import BaseModel, Field
from rich.console import Console

from pyglimmer_toolkit.utils.hashing import sha256_of_file

console = Console(stderr=True)

ProgressCallback = Callable[[float, str], None]


def _decompile_one_pyc(
    pyc_path: Path,
    out_dir: Path,
    pycdc_exe: Optional[Path],
    pylingual_cmd: Optional[list[str]],
    allow_dis_fallback: bool,
    use_cache: bool,
) -> tuple[bool, str]:
    """Module-level ProcessPool worker adapter for decompile_file.

    MUST be module-level (not a closure) so it pickles for Windows spawn.
    Bound into a functools.partial with all config except ``pyc_path``, then
    passed as ``decompile_func`` to parallel_decompile_files.

    Returns ``(ok, note)`` — parallel_decompile_files wraps this into
    ``(pyc_path, ok, note)``.

    CONCURRENCY NOTE: decompile_file consults and populates the
    DecompilerCache (core/cache.py). The cache's index.json
    read-modify-write in _save_index is NOT process-safe — concurrent
    ProcessPool workers would race on index.json and silently lose entries
    (last writer wins). This is why StripperConfig.parallel_decompile
    defaults to False. Before flipping that flag to True in production,
    gate _save_index (and get's stale-entry pop) behind a file lock.
    """
    try:
        from pyglimmer_toolkit.core import decompile as _dec
        _out, backend, _pyver = _dec.decompile_file(
            input_path=pyc_path,
            out_dir=out_dir,
            pycdc_exe=pycdc_exe,
            pylingual_cmd=pylingual_cmd,
            allow_dis_fallback=allow_dis_fallback,
            use_cache=use_cache,
        )
        return (backend != "none"), str(_out)
    except Exception as exc:
        return False, str(exc)


class PipelineStage(str, Enum):
    """The four pipeline stages."""

    EXTRACT = "extract"
    UNWRAP = "unwrap"
    DECOMPILE = "decompile"
    LLM_CLEANUP = "llm_cleanup"


class StripperConfig(BaseModel):
    """Inputs to a stripper job."""

    target: Path
    out_dir: Path
    llm_backend: Optional[str] = None  # "ollama::14b", "anthropic", "openai"
    send_to_cloud: bool = False  # Hard gate - must be True to use Anthropic/OpenAI
    llm_base_url: Optional[str] = None   # custom/override endpoint for the cleanup LLM
    llm_api_key: Optional[str] = None    # forwarded explicitly (no env side-effect)
    timeout_seconds: int = 600
    # Optional user-supplied paths to keep the project off the § 1201 / static-link
    # GPL entanglements. See 04_LEGAL_AND_SAFETY.md.
    decompiler_path: Optional[Path] = None  # directory containing pycdc binary
    pylingual_model_path: Optional[Path] = None  # local pylingual model dir
    pyinstxtractor_path: Optional[Path] = None  # pyinstxtractor.py (for .exe input)
    # Dev-only: allow a structural dis-based fallback when neither pycdc
    # nor pylingual is available.  Not for production use; produces
    # incomplete source for non-trivial bytecode.  See core/decompile.py.
    allow_dis_fallback: bool = False
    # W2: cache decompiled output by .pyc content hash so re-runs are free.
    use_cache: bool = True
    # W4: parallelize the unwrap loop across files (ThreadPool; no freeze_support needed).
    parallel_unwrap: bool = True
    # W4 (stretch): parallelize decompile across .pyc via ProcessPool.
    # DEFAULT False — the DecompilerCache index.json read-modify-write
    # (core/cache.py:_save_index) is NOT process-safe, so concurrent workers
    # would race and lose cache entries. The wiring is complete and picklable,
    # but the flag stays off until _save_index is gated behind a file lock.
    # See _decompile_one_pyc below and Task 2's review note in the plan.
    parallel_decompile: bool = False


class ExtractResult(BaseModel):
    """Result of the EXTRACT stage."""

    success: bool
    extracted_path: Optional[Path] = None
    extracted_files: list[Path] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class UnwrapResult(BaseModel):
    """Result of the UNWRAP stage."""

    success: bool
    iterations: int = 0
    unwrapped_path: Optional[Path] = None
    notes: list[str] = Field(default_factory=list)


class DecompileResult(BaseModel):
    """Result of the DECOMPILE stage."""

    success: bool
    decompiler_used: str = "none"  # "pycdc" | "pylingual" | "uncompyle6" | "none"
    decompiled_path: Optional[Path] = None
    python_version_detected: str = "unknown"
    notes: list[str] = Field(default_factory=list)


class CleanupResult(BaseModel):
    """Result of the optional LLM CLEANUP stage."""

    success: bool
    model: Optional[str] = None
    cleaned_path: Optional[Path] = None
    tokens_used: int = 0
    notes: list[str] = Field(default_factory=list)


class PipelineResult(BaseModel):
    """Top-level pipeline result: aggregates all four stage results."""

    success: bool
    target_sha256: str
    extract: ExtractResult
    unwrap: UnwrapResult
    decompile: DecompileResult
    cleanup: Optional[CleanupResult] = None
    duration_seconds: float = 0.0
    exit_code: int = 0  # 0 ok, 2 extract-failed, 3 unwrap-failed, 4 decompile-failed

    def summary_panel(self):
        """Render a Rich panel summarizing the full pipeline outcome."""
        from rich.panel import Panel

        lines = [
            f"target_sha256: {self.target_sha256[:16]}...",
            f"extract: {'OK' if self.extract.success else 'FAIL'}",
            f"unwrap:  {'OK' if self.unwrap.success else 'FAIL'} ({self.unwrap.iterations} iters)",
            f"decompile: {'OK' if self.decompile.success else 'FAIL'} ({self.decompile.decompiler_used})",
        ]
        if self.cleanup is not None:
            lines.append(
                f"llm_cleanup: {'OK' if self.cleanup.success else 'FAIL'} ({self.cleanup.model})"
            )
        body = "\n".join(lines)
        return Panel(
            body,
            title="Python Stripper Pipeline",
            border_style="green" if self.success else "red",
        )


class GenericPythonStripper:
    """Orchestrates the four-stage Python-stripper pipeline.

    Implementation status: STUB. All stage methods return placeholder results
    until the upstream CLI integrations are wired up.
    """

    def __init__(self, config: StripperConfig) -> None:
        self._config = config

    def extract(self) -> ExtractResult:
        """EXTRACT stage.

        Routes the target to one of three handlers based on sniff() output:
            - 'pyinstaller' -> pyinstxtractor (user-supplied)
            - 'pyc'         -> copy + record Python version
            - 'py'          -> passthrough copy
        """
        from pyglimmer_toolkit.core.extract import (
            extract_py,
            extract_pyc,
            extract_pyinstaller,
            sniff,
        )

        target = self._config.target
        notes: list[str] = []
        kind = sniff(target)
        out_dir = self._config.out_dir / "extracted"

        if kind == "pyinstaller":
            extracted_path, extracted_files = extract_pyinstaller(
                target, out_dir, self._config.pyinstxtractor_path, notes
            )
        elif kind == "pyc":
            extracted_path, extracted_files = extract_pyc(target, out_dir, notes)
        elif kind == "py":
            extracted_path, extracted_files = extract_py(target, out_dir, notes)
        else:
            return ExtractResult(
                success=False,
                notes=[f"unrecognized target: {target} (sniff returned '{kind}')"],
            )

        success = extracted_path is not None
        return ExtractResult(
            success=success,
            extracted_path=extracted_path,
            extracted_files=extracted_files,
            notes=notes,
        )

    def unwrap(self, extracted: ExtractResult) -> UnwrapResult:
        """UNWRAP stage.

        Iteratively peel obfuscation layers off the extracted source until
        stable. L1 (base64) and L5 (lambda wall) recover to text; L2/L3
        (marshal variants) hand off to Stage 4 via a code-object marker.
        """
        from pyglimmer_toolkit.core.unwrap import unwrap_file

        if not extracted.success or extracted.extracted_path is None:
            return UnwrapResult(
                success=False,
                notes=["unwrap: nothing to unwrap (extract failed or no path)"],
            )

        extracted_path = extracted.extracted_path
        notes: list = []

        # If extract produced a single .py file, unwrap it.  If it produced
        # a folder (PyInstaller bundle), unwrap each .pyc inside it and
        # leave a note.  We don't try to merge multi-file results here -
        # the v1 test bench only ever produces a single file per case.
        if extracted_path.is_file():
            out_dir = self._config.out_dir / "unwrapped"
            unwrapped_path, file_notes, iterations = unwrap_file(extracted_path, out_dir)
            notes.extend(file_notes)
        elif extracted_path.is_dir():
            out_dir = self._config.out_dir / "unwrapped"
            out_dir.mkdir(parents=True, exist_ok=True)
            py_files = list(extracted_path.rglob("*.py"))
            unwrapped_path = out_dir
            iterations = 0
            failed: list[str] = []

            def _unwrap_one(p):
                # Adapter: unwrap_file returns (path, notes, iterations) [3-tuple];
                # parallel_process_files wants (success, note) [2-tuple]. Stash the
                # iteration count in the note so we can sum it back.
                # NOTE: this closure captures `out_dir` and won't pickle — fine for
                # ThreadPool (Task 4), but if Task 6 moves unwrap to ProcessPool,
                # hoist this to module level and pass out_dir as an arg.
                _, _notes, n_it = unwrap_file(p, out_dir)
                return True, str(n_it)

            if self._config.parallel_unwrap and len(py_files) > 1:
                from pyglimmer_toolkit.core.parallel_utils import parallel_process_files
                results = parallel_process_files(py_files, _unwrap_one)
                iterations = sum(int(n) for _, ok, n in results if ok)
                for p, ok, n in results:
                    if not ok:
                        failed.append(f"{p.name}: {n}")
            else:
                for p in py_files:
                    try:
                        _, _notes, n_it = unwrap_file(p, out_dir)
                        iterations += n_it
                    except Exception as exc:
                        failed.append(f"{p.name}: {exc}")
            pyc_files = list(extracted_path.rglob("*.pyc"))
            for p in pyc_files:
                shutil.copy2(p, out_dir / p.name)
                notes.append(f"copied .pyc (decompile-stage input): {p.name}")
            if failed:
                # Partial recovery is more useful for a stripper than aborting the
                # whole batch, so success stays True if we got any output. But the
                # user MUST be able to see which files failed — surface them.
                notes.append(f"unwrap: {len(failed)} file(s) failed:")
                notes.extend(f"  - {msg}" for msg in failed)
        else:
            return UnwrapResult(
                success=False,
                notes=[f"unwrap: extracted path is neither file nor dir: {extracted_path}"],
            )

        return UnwrapResult(
            success=True,
            iterations=iterations,
            unwrapped_path=unwrapped_path,
            notes=notes,
        )

    def decompile(self, unwrapped: UnwrapResult) -> DecompileResult:
        """DECOMPILE stage.

        Hand the unwrapped output to ``core.decompile.decompile_file``,
        which routes to pycdc (Python <=3.10) or pylingual (>=3.11) via
        subprocess.  A dev-only ``dis``-based structural fallback is
        available behind ``StripperConfig.allow_dis_fallback`` so the
        test bench can score L6 cases without requiring pycdc or a
        pylingual model to be installed.
        """
        from pyglimmer_toolkit.core import decompile as _decompile

        if unwrapped.unwrapped_path is None or not unwrapped.unwrapped_path.exists():
            return DecompileResult(
                success=False,
                notes=["decompile: unwrap produced no path; nothing to decompile"],
            )

        # Build the pylingual command.  We shell out to ``pylingual`` (which
        # must be on PATH, e.g. via ``uv tool install pylingual``).  We
        # pass ``--quiet`` to suppress rich console output, which
        # crashes on cp1252 Windows consoles.  The model is auto-resolved
        # from pylingual's bundled decompiler_config.yaml which points
        # at the HuggingFace model repos.
        pylingual_cmd = None
        if self._config.pylingual_model_path is not None:
            pylingual_cmd = ["pylingual", "--quiet"]

        # Build the pycdc exe path.  We accept either a directory (we
        # append the conventional binary name) or an explicit file path.
        pycdc_exe = None
        if self._config.decompiler_path is not None:
            if self._config.decompiler_path.is_dir():
                candidate = self._config.decompiler_path / ("pycdc.exe" if sys.platform == "win32" else "pycdc")
                if candidate.exists():
                    pycdc_exe = candidate
            elif self._config.decompiler_path.is_file():
                pycdc_exe = self._config.decompiler_path

        decompile_out_dir = self._config.out_dir / "decompiled"

        # Enumerate .pyc inputs. If unwrap produced a directory of .pyc,
        # we CAN parallelize across them (W4 ProcessPool). The flag defaults
        # to False (see StripperConfig) so in practice we take the single-call
        # fallback below.
        unwrapped_path = unwrapped.unwrapped_path
        if unwrapped_path.is_dir():
            pyc_inputs = sorted(unwrapped_path.rglob("*.pyc"))
        else:
            pyc_inputs = [unwrapped_path] if unwrapped_path.suffix == ".pyc" else []

        if self._config.parallel_decompile and len(pyc_inputs) > 1:
            # Dormant branch: flag defaults to False. The smoke test verifies
            # picklability + index-keyed result ordering only — the backend
            # attribution below and end-to-end recovery are NOT covered;
            # validate before enabling. See _decompile_one_pyc for the
            # cache-concurrency reason the flag stays off.
            import functools
            from pyglimmer_toolkit.core.parallel_decompile import parallel_decompile_files

            worker = functools.partial(
                _decompile_one_pyc,
                out_dir=decompile_out_dir,
                pycdc_exe=pycdc_exe,
                pylingual_cmd=pylingual_cmd,
                allow_dis_fallback=self._config.allow_dis_fallback,
                use_cache=self._config.use_cache,
            )
            results = parallel_decompile_files(
                pyc_inputs, worker,
                on_progress=lambda f, m: None,
            )
            ok_results = [(p, ok, note) for p, ok, note in results if ok]
            failed = [(p, note) for p, ok, note in results if not ok]
            decompiled_path = decompile_out_dir / (pyc_inputs[0].stem + ".py")
            backend = "pycdc" if ok_results else "none"
            pyver = _decompile.detect_python_version(pyc_inputs[0])
            notes: list[str] = [
                f"decompile: parallel ProcessPool recovered {len(ok_results)}/{len(pyc_inputs)} .pyc files",
            ]
            if failed:
                notes.append(f"  {len(failed)} file(s) failed:")
                notes.extend(f"    - {p.name}: {note}" for p, note in failed)
        else:
            decompiled_path, backend, pyver = _decompile.decompile_file(
                input_path=unwrapped_path,
                out_dir=decompile_out_dir,
                pycdc_exe=pycdc_exe,
                pylingual_cmd=pylingual_cmd,
                allow_dis_fallback=self._config.allow_dis_fallback,
                use_cache=self._config.use_cache,
            )
            notes = [f"decompile: {backend} recovered source from {unwrapped_path.name}"]

        if backend == "none":
            return DecompileResult(
                success=False,
                decompiler_used="none",
                python_version_detected=pyver,
                notes=notes + [f"  Wrote placeholder to {decompiled_path}"],
            )

        return DecompileResult(
            success=True,
            decompiler_used=backend,
            decompiled_path=decompiled_path,
            python_version_detected=pyver,
            notes=notes,
        )

    def llm_cleanup(
        self,
        decompiled_result: DecompileResult,
        model: Callable[[str], str],
        on_progress: ProgressCallback,
    ) -> CleanupResult:
        """LLM CLEANUP stage.

        Hand the decompiled source to ``core.cleanup.llm_cleanup_file``
        and let it dispatch to the configured backend.  When no
        `model` callable is supplied we still go through the
        default-Ollama path, which gracefully no-ops if no local
        server is running.  Cloud backends (anthropic/openai) require
        ``send_to_cloud=True`` in StripperConfig.
        """
        from pyglimmer_toolkit.core import cleanup as _cleanup

        if decompiled_result.decompiled_path is None or not decompiled_result.decompiled_path.exists():
            return CleanupResult(
                success=False,
                notes=["llm_cleanup: decompile produced no path; nothing to clean"],
            )

        # Parse the configured backend out of llm_backend.  We accept
        # formats like "ollama:14b", "ollama::14b", "anthropic:opus",
        # "openai:gpt-4o", or bare "ollama".
        backend = "ollama"
        model_name = "qwen2.5-coder:14b"  # a reasonable default for code cleanup
        if self._config.llm_backend:
            parts = self._config.llm_backend.split(":", 1)
            backend = parts[0] or "ollama"
            if len(parts) == 2 and parts[1]:
                model_name = parts[1].lstrip(":") or model_name

        cleanup_out_dir = self._config.out_dir / "cleaned"
        cleaned_path, changed, tokens, message = _cleanup.llm_cleanup_file(
            input_path=decompiled_result.decompiled_path,
            out_dir=cleanup_out_dir,
            model_fn=model,
            backend=backend,
            model_name=model_name,
            send_to_cloud=self._config.send_to_cloud,
            timeout=self._config.timeout_seconds,
            base_url=self._config.llm_base_url,
            api_key=self._config.llm_api_key,
        )

        return CleanupResult(
            success=True,
            model=f"{backend}:{model_name}",
            cleaned_path=cleaned_path,
            tokens_used=tokens,
            notes=[message, f"  cleaned path: {cleaned_path}", f"  changed: {changed}"],
        )

    def run_pipeline(self, on_progress: ProgressCallback) -> PipelineResult:
        """Top-level: run EXTRACT -> UNWRAP -> DECOMPILE -> (optional) LLM_CLEANUP.

        Implementation status: STUB-ORCHESTRATOR. Each stage is its own stub;
        once they're implemented this orchestrator just chains them and writes
        `.pyglimmer_cache/<sha>/state.json` after each stage for resumability.
        """
        target = self._config.target
        if not target.exists():
            raise FileNotFoundError(f"Target does not exist: {target}")

        target_hash = sha256_of_file(target)
        on_progress(0.0, "STUB: pipeline orchestrator")

        extract_result = self.extract()
        on_progress(0.25, "STUB: extract done")
        unwrap_result = self.unwrap(extract_result)
        on_progress(0.50, "STUB: unwrap done")
        decompile_result = self.decompile(unwrap_result)
        on_progress(0.75, "STUB: decompile done")

        cleanup_result: Optional[CleanupResult] = None
        if self._config.llm_backend is not None:
            # In the real impl, `model` is a callable wrapping the LLM client.
            # Passing None lets llm_cleanup_file dispatch to the configured backend
            # via StripperConfig.llm_backend (ollama/anthropic/openai/custom).
            cleanup_result = self.llm_cleanup(
                decompiled_result=decompile_result,
                model=None,
                on_progress=on_progress,
            )
            on_progress(1.0, "llm_cleanup dispatched")

        return PipelineResult(
            success=False,
            target_sha256=target_hash,
            extract=extract_result,
            unwrap=unwrap_result,
            decompile=decompile_result,
            cleanup=cleanup_result,
        )
