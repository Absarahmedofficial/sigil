# PipelinePage — Main strip/pipeline tab with full options.
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFileDialog,
    QComboBox,
    QSpinBox,
    QCheckBox,
    QGroupBox,
    QFormLayout,
    QFrame,
)

from ..theme import (
    BG_ROOT, BG_BASE, BG_RAISED, BG_OVERLAY,
    BORDER, BORDER_FOCUS,
    TEXT_PRIMARY, TEXT_SECONDARY, TEXT_TERTIARY,
    ACCENT, ACCENT_HOVER, ACCENT_SUBTLE,
    DANGER, WARNING, INFO,
    FONT_TITLE, FONT_HEADING, FONT_BODY, FONT_SMALL, FONT_MONO,
    SP, S, M, L, XL, R_SM, R_MD, R_LG,
)
from ..widgets import FileDropZone, AnimatedProgressBar, ResultTable, TerminalWidget, PipelineStages
from ..app_state import get_state
from ..workers import PipelineWorker
from ..recent_files import RecentFiles


class PipelinePage(QWidget):
    """Pipeline tab — run deobfuscation pipeline."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._worker: PipelineWorker | None = None
        self._worker_thread: QThread | None = None
        self._target_path: Path | None = None
        self._out_dir: Path = Path("./out")

        self._setup_ui()
        self._apply_theme()

    def _setup_ui(self) -> None:
        """Build the page layout."""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title = QLabel("Pipeline")
        title.setObjectName("title")
        title.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 14pt; font-weight: 600;")
        subtitle = QLabel("Run the full deobfuscation pipeline")
        subtitle.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        subtitle.setWordWrap(True)
        header.addWidget(title)
        header.addWidget(subtitle)
        header.addStretch()
        main_layout.addLayout(header)

        # Pipeline stages indicator
        self.stages_widget = PipelineStages(self)
        main_layout.addWidget(self.stages_widget)

        # File drop zone
        self.drop_zone = FileDropZone("Drop target file here", self)
        self.drop_zone.file_selected.connect(self._on_file_selected)
        main_layout.addWidget(self.drop_zone)

        # Options group
        options_group = QGroupBox("Pipeline Options")
        options_group.setStyleSheet(f"""
            QGroupBox {{
                border: 1px solid {BORDER};
                border-radius: 6px;
                margin-top: 12px;
                padding-top: 12px;
                font-weight: 500;
                color: {TEXT_PRIMARY};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 12px;
                padding: 0 8px;
                color: {TEXT_PRIMARY};
            }}
        """)
        options_layout = QFormLayout(options_group)
        options_layout.setContentsMargins(16, 24, 16, 12)
        options_layout.setSpacing(8)

        # Output directory picker
        out_row = QHBoxLayout()
        self.out_path_label = QLabel(str(self._out_dir))
        self.out_path_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        self.out_browse_btn = QPushButton("Browse...")
        self.out_browse_btn.setFixedWidth(100)
        self.out_browse_btn.clicked.connect(self._browse_out_dir)
        out_row.addWidget(self.out_path_label, 1)
        out_row.addWidget(self.out_browse_btn)
        options_layout.addRow("Output directory:", out_row)

        # Decompiler picker
        decomp_row = QHBoxLayout()
        self.decomp_path_label = QLabel("None (use fallback)")
        self.decomp_path_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        self.decomp_browse_btn = QPushButton("Browse...")
        self.decomp_browse_btn.setFixedWidth(100)
        self.decomp_browse_btn.clicked.connect(self._browse_decompiler)
        self._decompiler_path: Path | None = None
        decomp_row.addWidget(self.decomp_path_label, 1)
        decomp_row.addWidget(self.decomp_browse_btn)
        options_layout.addRow("Decompiler:", decomp_row)

        # LLM backend dropdown
        self.llm_combo = QComboBox()
        self.llm_combo.addItems([
            "(none)",
            "ollama:gpt-4o",
            "ollama:deepseek-coder",
            "anthropic:claude-3-5-sonnet-20241022",
            "openai:gpt-4o",
            "openai:gpt-4o-mini",
        ])
        self.llm_combo.setCurrentIndex(0)
        self.llm_combo.setStyleSheet(f"""
            QComboBox {{
                background-color: {BG_OVERLAY};
                border: 1px solid {BORDER};
                border-radius: 6px;
                padding: 8px 12px;
                color: {TEXT_PRIMARY};
            }}
        """)
        options_layout.addRow("LLM Backend:", self.llm_combo)

        # Timeout spinner
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(10, 600)
        self.timeout_spin.setValue(120)
        self.timeout_spin.setSuffix(" s")
        self.timeout_spin.setStyleSheet(f"""
            QSpinBox {{
                background-color: {BG_OVERLAY};
                border: 1px solid {BORDER};
                border-radius: 6px;
                padding: 6px 10px;
                color: {TEXT_PRIMARY};
            }}
        """)
        options_layout.addRow("Timeout:", self.timeout_spin)

        # Cloud opt-in checkbox
        self.cloud_check = QCheckBox("Send to cloud (required for Anthropic/OpenAI)")
        self.cloud_check.setChecked(False)
        self.cloud_check.setStyleSheet(f"""
            QCheckBox {{
                color: {TEXT_PRIMARY};
                spacing: 8px;
            }}
            QCheckBox::indicator {{
                width: 18px;
                height: 18px;
                border-radius: 4px;
                border: 1px solid {BORDER};
                background-color: {BG_OVERLAY};
            }}
            QCheckBox::indicator:checked {{
                background-color: {ACCENT};
                border-color: {ACCENT};
            }}
        """)
        options_layout.addRow("", self.cloud_check)

        main_layout.addWidget(options_group)

        # Controls row
        controls = QHBoxLayout()
        controls.setSpacing(8)

        self.run_btn = QPushButton("Run Pipeline")
        self.run_btn.setObjectName("primary")
        self.run_btn.setEnabled(False)
        self.run_btn.clicked.connect(self._run_pipeline)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_pipeline)

        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self._clear_results)

        controls.addWidget(self.run_btn)
        controls.addWidget(self.cancel_btn)
        controls.addWidget(self.clear_btn)
        controls.addStretch()

        main_layout.addLayout(controls)

        # Progress bar
        self.progress = AnimatedProgressBar(self)
        self.progress.setVisible(False)
        main_layout.addWidget(self.progress)

        # Error panel (hidden by default)
        self.error_panel = self._create_error_panel()
        main_layout.addWidget(self.error_panel)

        # Split view: log terminal and results
        split = QHBoxLayout()
        split.setSpacing(8)

        # Log widget (left, larger)
        log_container = QVBoxLayout()
        log_label = QLabel("Output Log")
        log_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt; font-weight: 600;")
        self.log_widget = TerminalWidget(self)
        self.log_widget.setMaximumHeight(200)
        log_container.addWidget(log_label)
        log_container.addWidget(self.log_widget)

        # Results table (right, smaller)
        results_container = QVBoxLayout()
        results_label = QLabel("Results")
        results_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt; font-weight: 600;")
        self.results_table = ResultTable(self)
        results_container.addWidget(results_label)
        results_container.addWidget(self.results_table)

        split.addLayout(log_container, 2)
        split.addLayout(results_container, 1)

        main_layout.addLayout(split)
        main_layout.addStretch()

    def _apply_theme(self) -> None:
        """Page inherits global QSS — no per-page overrides needed."""
        self.setStyleSheet("")

    def _create_error_panel(self) -> QFrame:
        """Create the styled error panel widget."""
        panel = QFrame()
        panel.setObjectName("error_panel")
        panel.setVisible(False)
        panel.setStyleSheet(f"""
            QFrame#error_panel {{
                background-color: rgba(248, 81, 73, 0.1);
                border: 1px solid #f85149;
                border-radius: 8px;
                padding: 12px;
                margin-bottom: 8px;
            }}
        """)

        layout = QHBoxLayout(panel)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(12)

        # Error icon
        error_icon = QLabel("✗")
        error_icon.setStyleSheet("color: #f85149; font-size: 18pt; font-weight: bold;")
        layout.addWidget(error_icon)

        # Error content
        content = QVBoxLayout()
        content.setSpacing(2)

        self._error_title = QLabel("Pipeline Failed")
        self._error_title.setStyleSheet("color: #f85149; font-weight: 600; font-size: 10pt;")
        content.addWidget(self._error_title)

        self._error_message = QLabel()
        self._error_message.setWordWrap(True)
        self._error_message.setStyleSheet("color: #e6edf3; font-size: 10pt;")
        content.addWidget(self._error_message)

        layout.addLayout(content, 1)

        # Buttons
        btn_layout = QVBoxLayout()
        btn_layout.setSpacing(6)

        retry_btn = QPushButton("Retry")
        retry_btn.setObjectName("primary")
        retry_btn.setFixedWidth(80)
        retry_btn.clicked.connect(self._on_retry)
        btn_layout.addWidget(retry_btn)

        view_logs_btn = QPushButton("View Logs")
        view_logs_btn.setFixedWidth(80)
        view_logs_btn.clicked.connect(self._on_view_logs)
        btn_layout.addWidget(view_logs_btn)

        close_btn = QPushButton("✕")
        close_btn.setFixedSize(28, 28)
        close_btn.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                border: none;
                color: #7d8590;
                font-size: 14pt;
            }
            QPushButton:hover {
                color: #e6edf3;
            }
        """)
        close_btn.clicked.connect(self._hide_error_panel)
        btn_layout.addWidget(close_btn)

        layout.addLayout(btn_layout)

        return panel

    def _on_file_selected(self, path: str) -> None:
        """Handle file selection."""
        self._target_path = Path(path)
        self.run_btn.setEnabled(True)
        self.run_btn.setText(f"Run Pipeline: {self._target_path.name}")

    def _browse_out_dir(self) -> None:
        """Browse for output directory."""
        path = QFileDialog.getExistingDirectory(
            self,
            "Select Output Directory",
            str(self._out_dir),
        )
        if path:
            self._out_dir = Path(path)
            self.out_path_label.setText(str(self._out_dir))

    def _browse_decompiler(self) -> None:
        """Browse for decompiler binary."""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Decompiler Binary",
            "",
            "All Files (*.*)"
        )
        if path:
            self._decompiler_path = Path(path)
            self.decomp_path_label.setText(path)
            self.decomp_path_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 10pt;")

    def _run_pipeline(self) -> None:
        """Start pipeline in a worker thread."""
        if not self._target_path:
            return

        # Ensure output directory exists
        self._out_dir.mkdir(parents=True, exist_ok=True)

        self._clear_results()
        self._set_running(True)

        # Get LLM backend
        llm_text = self.llm_combo.currentText()
        llm_backend = None if llm_text == "(none)" else llm_text

        # Create worker and thread
        self._worker_thread = QThread()
        state = get_state()
        self._worker = PipelineWorker(
            target=self._target_path,
            out_dir=self._out_dir,
            mode="strip",
            decompiler=self._decompiler_path,
            llm_backend=llm_backend,
            llm_api_key=state.llm_api_key or None,
            send_to_cloud=self.cloud_check.isChecked(),
            timeout=self.timeout_spin.value(),
        )
        self._worker.moveToThread(self._worker_thread)

        # Connect signals
        self._worker_thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.log_line.connect(self.log_widget.append_line)
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.error.connect(self._worker_thread.quit)
        self._worker.finished.connect(self._worker_thread.quit)
        self._worker_thread.finished.connect(self._cleanup_thread)

        # Start
        self._worker_thread.start()

    def _on_progress(self, fraction: float, message: str) -> None:
        """Handle progress updates and map to pipeline stages."""
        self.progress.set_progress(fraction, message)

        # Map progress to stages
        if fraction < 0.25:
            self.stages_widget.set_stage_status("EXTRACT", "running")
        elif fraction < 0.5:
            self.stages_widget.set_stage_status("EXTRACT", "success")
            self.stages_widget.set_stage_status("UNWRAP", "running")
        elif fraction < 0.75:
            self.stages_widget.set_stage_status("EXTRACT", "success")
            self.stages_widget.set_stage_status("UNWRAP", "success")
            self.stages_widget.set_stage_status("DECOMPILE", "running")
        elif fraction < 1.0:
            self.stages_widget.set_stage_status("EXTRACT", "success")
            self.stages_widget.set_stage_status("UNWRAP", "success")
            self.stages_widget.set_stage_status("DECOMPILE", "success")
            self.stages_widget.set_stage_status("CLEANUP", "running")

    def _on_finished(self, result: dict) -> None:
        """Handle successful pipeline."""
        self._set_running(False)
        self.progress.set_progress(1.0, "Pipeline complete")
        self.stages_widget.complete_all()
        self.error_panel.setVisible(False)

        # Add to recent files
        if self._target_path:
            RecentFiles().add(str(self._target_path.resolve()))
            self.drop_zone.update_recent_files()

        rows = [
            ("Status", "SUCCESS"),
            ("Target", result.get("target", "(unknown)")),
            ("Output", result.get("out_dir", "(unknown)")),
        ]
        self.results_table.set_results(rows)

    def _on_error(self, message: str) -> None:
        """Handle pipeline error."""
        self._set_running(False)
        self.progress.set_error(f"Error: {message}")

        # Show error panel
        self._error_message.setText(message or "Unknown error occurred")
        self.error_panel.setVisible(True)

        # Parse error to find failing stage, or mark all stages if none identified
        failing_stage = self._parse_failing_stage(message)
        if failing_stage:
            self.stages_widget.mark_failed_stage(failing_stage)
        else:
            for stage in ["EXTRACT", "UNWRAP", "DECOMPILE", "CLEANUP"]:
                self.stages_widget.set_stage_status(stage, "failed")

        rows = [
            ("Status", "FAILED"),
            ("Error", message),
        ]
        self.results_table.set_results(rows)

    def _parse_failing_stage(self, message: str) -> str | None:
        """Parse error message to extract the failing stage name."""
        message_lower = message.lower()
        # Use word boundaries to avoid partial matches
        stage_patterns = [
            (r'\bextract\b', "EXTRACT"),
            (r'\bunwrap\b', "UNWRAP"),
            (r'\bdecompil\w*\b', "DECOMPILE"),  # matches decompile, decompiling, decompiled
            (r'\bcleanu\w*\b', "CLEANUP"),       # matches cleanup, cleaning
        ]
        for pattern, stage in stage_patterns:
            if re.search(pattern, message_lower):
                return stage
        return None

    def _on_retry(self) -> None:
        """Retry the pipeline."""
        self.error_panel.setVisible(False)
        # Tear down old thread if it's still running to prevent
        # late signals from the old worker crashing the new one
        if self._worker_thread and self._worker_thread.isRunning():
            self._worker_thread.quit()
            self._worker_thread.wait()
        self._run_pipeline()

    def _on_view_logs(self) -> None:
        """Scroll log widget to show errors."""
        # Scroll the terminal to the end to show latest output
        self.log_widget.verticalScrollBar().setValue(
            self.log_widget.verticalScrollBar().maximum()
        )

    def _hide_error_panel(self) -> None:
        """Hide the error panel."""
        if self.error_panel:
            self.error_panel.setVisible(False)

    def _clear_results(self) -> None:
        """Clear all results and reset state."""
        self.progress.reset()
        self.progress.setVisible(False)
        self.log_widget.clear()
        self.results_table.table.setRowCount(0)
        self.stages_widget.reset_all()
        self.error_panel.setVisible(False)
        if self._target_path:
            self.run_btn.setText(f"Run Pipeline: {self._target_path.name}")

    def _set_running(self, running: bool) -> None:
        """Update UI state during operation."""
        self.run_btn.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        self.clear_btn.setEnabled(not running)
        self.drop_zone.setEnabled(not running)
        self.progress.setVisible(running)
        if running:
            self.progress.set_progress(0.0, "Starting pipeline...")

    def _cancel_pipeline(self) -> None:
        """Cancel the running operation."""
        if self._worker and self._worker_thread and self._worker_thread.isRunning():
            self._worker.stop()
            self._worker_thread.quit()
            # Wait up to 3s for clean exit
            self._worker_thread.wait()
            if self._worker_thread.isRunning():
                self._worker_thread.terminate()
                self._worker_thread.wait()
            self._set_running(False)
            self.progress.set_error("Cancelled by user")

    def _cleanup_thread(self) -> None:
        """Clean up thread references."""
        if self._worker_thread:
            self._worker_thread.deleteLater()
            self._worker_thread = None
        if self._worker:
            self._worker.deleteLater()
            self._worker = None
