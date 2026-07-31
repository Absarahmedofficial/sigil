# PipelineWorker — runs `sigil strip` or `sigil pipeline` with full CLI options.
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot


class PipelineWorker(QObject):
    """Async worker that runs the deobfuscation pipeline."""

    progress = Signal(float, str)  # fraction, message
    log_line = Signal(str)         # single line of stdout/stderr
    finished = Signal(dict)        # final result dict
    error = Signal(str)            # error message

    def __init__(
        self,
        target: Path,
        out_dir: Path,
        mode: str = "strip",  # "strip" or "pipeline"
        decompiler: Path | None = None,
        llm_backend: str | None = None,
        llm_api_key: str | None = None,
        send_to_cloud: bool = False,
        timeout: int = 120,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._target = target
        self._out_dir = out_dir
        self._mode = mode
        self._decompiler = decompiler
        self._llm_backend = llm_backend
        self._llm_api_key = llm_api_key
        self._send_to_cloud = send_to_cloud
        self._timeout = timeout
        self._proc = None

    @Slot()
    def run(self) -> None:
        """Execute ``sigil <mode> --out ... <target>``."""
        import subprocess

        self.progress.emit(0.0, "Starting pipeline...")

        cmd = [
            sys.executable,
            "-m",
            "pyglimmer_toolkit.cli",
            self._mode,
            str(self._target),
            "--out",
            str(self._out_dir),
        ]

        if self._decompiler:
            cmd.extend(["--decompiler", str(self._decompiler)])

        if self._llm_backend:
            cmd.extend(["--llm", self._llm_backend])

        if self._llm_api_key:
            cmd.extend(["--llm-api-key", self._llm_api_key])

        if self._send_to_cloud:
            cmd.append("--send-to-cloud")

        cmd.extend(["--timeout", str(self._timeout)])

        # Run and stream output
        try:
            self.progress.emit(0.1, "Launching subprocess...")
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,  # line buffered
                cwd=_find_project_root(),
            )
            self._proc = proc

            # Stream lines
            for line in proc.stdout:
                line = line.rstrip("\n\r")
                self.log_line.emit(line)
                # Heuristic progress updates based on output
                self._guess_progress(line)

            returncode = proc.wait()
            if returncode != 0:
                self.error.emit(f"Pipeline failed with exit code {returncode}")
            else:
                self.progress.emit(1.0, "Pipeline complete")
                self.finished.emit({
                    "target": str(self._target),
                    "out_dir": str(self._out_dir),
                    "returncode": returncode,
                })

        except FileNotFoundError:
            self.error.emit("sigil CLI entry point not found")
        except Exception as exc:  # noqa: BLE001
            self.error.emit(str(exc))

    def stop(self) -> None:
        """Kill the subprocess if still running."""
        if getattr(self, "_proc", None):
            try:
                self._proc.kill()
            except Exception:
                pass

    def _guess_progress(self, line: str) -> None:
        """Emit progress updates based on output heuristics."""
        line_lower = line.lower()
        if "extract" in line_lower:
            self.progress.emit(0.25, "Extracting...")
        elif "unwrap" in line_lower:
            self.progress.emit(0.5, "Unwrapping...")
        elif "decompile" in line_lower:
            self.progress.emit(0.75, "Decompiling...")
        elif "cleanup" in line_lower:
            self.progress.emit(0.9, "LLM cleanup...")


def _find_project_root() -> Path:
    """Return the sigil-dist root (the directory that contains pyglimmer_toolkit/)."""
    # __file__ = .../sigil-dist/pyglimmer_toolkit/gui/workers/pipeline_worker.py
    # 1 parent = workers/
    # 2 parent = gui/
    # 3 parent = pyglimmer_toolkit/
    # 4 parent = sigil-dist/  ← this is what we need
    return Path(__file__).resolve().parent.parent.parent.parent
