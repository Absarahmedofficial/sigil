# TestPage — Self-test benchmark tab.
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFileDialog,
    QCheckBox,
    QGroupBox,
    QFormLayout,
)

from ..theme import (
    BG_RAISED, BG_OVERLAY, BORDER, BORDER_FOCUS,
    TEXT_PRIMARY, TEXT_SECONDARY, TEXT_TERTIARY,
    ACCENT, ACCENT_HOVER,
    DANGER,
    FONT_HEADING, FONT_BODY, FONT_SMALL,
    SP, S, M, L, XL, R_SM, R_MD, R_LG,
)
from ..widgets import AnimatedProgressBar, ResultTable, TerminalWidget
from ..workers import TestWorker


class TestPage(QWidget):
    """Self-Test tab — run internal consistency checks."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._worker: TestWorker | None = None
        self._worker_thread: QThread | None = None
        self._cases_dir: Path = Path("eval/cases")
        self._out_file: Path = Path("eval/report.json")
        self._decompiler_path: Path | None = None

        self._setup_ui()
        self._apply_theme()

    def _setup_ui(self) -> None:
        """Build the page layout."""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title = QLabel("Self-Test")
        title.setObjectName("title")
        title.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 16pt; font-weight: 600;")
        subtitle = QLabel("Run the obfuscated test bench")
        subtitle.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12pt;")
        header.addWidget(title)
        header.addWidget(subtitle)
        header.addStretch()
        main_layout.addLayout(header)

        # Options group
        options_group = QGroupBox("Test Options")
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

        # Cases directory picker
        cases_row = QHBoxLayout()
        self.cases_label = QLabel(str(self._cases_dir))
        self.cases_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        self.cases_browse_btn = QPushButton("Browse...")
        self.cases_browse_btn.setFixedWidth(100)
        self.cases_browse_btn.clicked.connect(self._browse_cases)
        cases_row.addWidget(self.cases_label, 1)
        cases_row.addWidget(self.cases_browse_btn)
        options_layout.addRow("Test cases:", cases_row)

        # Output file picker
        out_row = QHBoxLayout()
        self.out_label = QLabel(str(self._out_file))
        self.out_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        self.out_browse_btn = QPushButton("Browse...")
        self.out_browse_btn.setFixedWidth(100)
        self.out_browse_btn.clicked.connect(self._browse_out)
        out_row.addWidget(self.out_label, 1)
        out_row.addWidget(self.out_browse_btn)
        options_layout.addRow("Report output:", out_row)

        # Decompiler picker
        decomp_row = QHBoxLayout()
        self.decomp_label = QLabel("None (use fallback)")
        self.decomp_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        self.decomp_browse_btn = QPushButton("Browse...")
        self.decomp_browse_btn.setFixedWidth(100)
        self.decomp_browse_btn.clicked.connect(self._browse_decompiler)
        decomp_row.addWidget(self.decomp_label, 1)
        decomp_row.addWidget(self.decomp_browse_btn)
        options_layout.addRow("Decompiler:", decomp_row)

        # Cleanup checkbox
        self.cleanup_check = QCheckBox("Enable LLM cleanup pass")
        self.cleanup_check.setChecked(False)
        self.cleanup_check.setStyleSheet(f"""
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
        options_layout.addRow("", self.cleanup_check)

        main_layout.addWidget(options_group)

        # Controls row
        controls = QHBoxLayout()
        controls.setSpacing(8)

        self.run_btn = QPushButton("Run Self-Test")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self._run_test)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_test)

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
        """Global QSS handles all theming — no per-page overrides needed."""
        self.setStyleSheet("")

    def _browse_cases(self) -> None:
        """Browse for test cases directory."""
        path = QFileDialog.getExistingDirectory(
            self,
            "Select Test Cases Directory",
            str(self._cases_dir),
        )
        if path:
            self._cases_dir = Path(path)
            self.cases_label.setText(str(self._cases_dir))

    def _browse_out(self) -> None:
        """Browse for output report file."""
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Select Report Output File",
            str(self._out_file),
            "JSON Files (*.json)"
        )
        if path:
            self._out_file = Path(path)
            self.out_label.setText(str(self._out_file))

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
            self.decomp_label.setText(path)
            self.decomp_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 10pt;")

    def _run_test(self) -> None:
        """Start self-test in a worker thread."""
        self._clear_results()
        self._set_running(True)

        # Create worker and thread
        self._worker_thread = QThread()
        self._worker = TestWorker(
            cases_dir=self._cases_dir,
            out=self._out_file,
            decompiler=self._decompiler_path,
            with_cleanup=self.cleanup_check.isChecked(),
        )
        self._worker.moveToThread(self._worker_thread)

        # Connect signals
        self._worker_thread.started.connect(self._worker.run)
        self._worker.progress.connect(self.progress.set_progress)
        self._worker.log_line.connect(self.log_widget.append_line)
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.error.connect(self._worker_thread.quit)
        self._worker.finished.connect(self._worker_thread.quit)
        self._worker_thread.finished.connect(self._cleanup_thread)

        # Start
        self._worker_thread.start()

    def _on_finished(self, result: dict) -> None:
        """Handle successful test."""
        self._set_running(False)
        self.progress.set_progress(1.0, "Self-test complete")

        rows = [
            ("Status", "SUCCESS"),
            ("Cases dir", result.get("cases_dir", "(unknown)")),
            ("Report", result.get("out", "(unknown)")),
        ]
        self.results_table.set_results(rows)

    def _on_error(self, message: str) -> None:
        """Handle test error."""
        self._set_running(False)
        self.progress.set_error(f"Error: {message}")

        rows = [
            ("Status", "FAILED"),
            ("Error", message),
        ]
        self.results_table.set_results(rows)

    def _clear_results(self) -> None:
        """Clear all results and reset state."""
        self.progress.reset()
        self.progress.setVisible(False)
        self.log_widget.clear()
        self.results_table.table.setRowCount(0)

    def _set_running(self, running: bool) -> None:
        """Update UI state during operation."""
        self.run_btn.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        self.clear_btn.setEnabled(not running)
        self.progress.setVisible(running)
        if running:
            self.progress.set_progress(0.0, "Starting self-test...")

    def _cancel_test(self) -> None:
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
