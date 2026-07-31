# SettingsPage — LLM configuration + dependencies + defaults + about section.
from __future__ import annotations

import traceback
from pathlib import Path

import keyring
from PySide6.QtCore import Signal, QSettings, QThread
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFileDialog,
    QComboBox,
    QLineEdit,
    QSpinBox,
    QGroupBox,
    QFormLayout,
    QFrame,
    QTextEdit,
)
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

from ..theme import (
    BG_ROOT, BG_BASE, BG_RAISED, BG_OVERLAY,
    BORDER, BORDER_FOCUS,
    TEXT_PRIMARY, TEXT_SECONDARY, TEXT_TERTIARY,
    ACCENT, ACCENT_HOVER, ACCENT_SUBTLE,
    DANGER, WARNING, INFO,
    FONT_TITLE, FONT_HEADING, FONT_BODY, FONT_SMALL, FONT_MONO,
    SP, S, M, L, XL, R_SM, R_MD, R_LG,
)
from ..app_state import get_state
from ..dependency_manager import DependencyChecker, DependencyInstaller


# ---------------------------------------------------------------------------
# Helper: colored dot pixmap
# ---------------------------------------------------------------------------
def _make_dot(width: int = 16, height: int = 16,
              color: str = "#4ade80", radius: float = 8.0) -> QPixmap:
    """Return a solid-color circular pixmap."""
    pix = QPixmap(width, height)
    pix.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(QPointF(width / 2, height / 2), radius, radius)
    painter.end()
    return pix


# ---------------------------------------------------------------------------
# Status icon helper
# ---------------------------------------------------------------------------
from PySide6.QtCore import Qt, QPointF


def _status_label(status: str, parent: QWidget | None = None) -> tuple[QLabel, QLabel]:
    """
    Return (dot_label, text_label) for a dependency status.
    ``status`` is one of "found" or "missing".
    """
    dot = QLabel(parent)
    if status == "found":
        pix = _make_dot(color="#4ade80")  # green
        dot.setPixmap(pix)
        dot.setFixedSize(16, 16)
        txt = QLabel("Installed", parent)
        txt.setStyleSheet(f"color: #4ade80; font-size: 10pt;")
    else:
        pix = _make_dot(color="#f87171")  # red
        dot.setPixmap(pix)
        dot.setFixedSize(16, 16)
        txt = QLabel("Not Found", parent)
        txt.setStyleSheet(f"color: #f87171; font-size: 10pt;")
    return dot, txt


# ---------------------------------------------------------------------------
# Worker thread for background installation
# ---------------------------------------------------------------------------
class InstallWorker(QThread):
    """Run DependencyInstaller.install_all() in the background and emit progress."""

    progress = Signal(str)          # (message,)
    finished = Signal(dict)         # (tool_name -> bool success,)

    def run(self) -> None:
        try:
            installer = DependencyInstaller()
            def progress_cb(progress: float, message: str) -> None:
                self.progress.emit(message)

            # install_all returns dict, not iterator
            result = installer.install_all(progress_callback=progress_cb)
            self.finished.emit(result)
        except Exception as exc:
            self.progress.emit(f"[ERROR] {exc}\n{traceback.format_exc()}")
            self.finished.emit({})


# ---------------------------------------------------------------------------
# SettingsPage
# ---------------------------------------------------------------------------
class SettingsPage(QWidget):
    """Settings tab — configure decompiler, LLM, dependencies, and output options."""

    # Emitted when settings are saved
    settings_changed = Signal(dict)

    # Persistent storage key prefix
    ORG = "pyglimmer"
    APP = "sigil"

    # Dependency definitions: (id, display_name, description)
    DEPENDENCIES = [
        ("pycdc",    "pycdc",    "Python Decompiler (3.6–3.12)"),
        ("pylingual","pylingual","ML Decompiler (3.11+)"),
        ("uv",       "uv",       "Package Manager"),
        ("git",      "git",      "Version Control"),
    ]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._settings = QSettings(self.ORG, self.APP)
        self._state = get_state()

        # Dependency status cache: name -> {"found": bool, "path": str}
        self._dep_status: dict[str, dict] = {}

        # Worker thread reference
        self._install_worker: InstallWorker | None = None

        self._setup_ui()
        self._apply_theme()
        self._load_settings()
        self._check_dependencies()

        # Wire saved API key into AppState so PipelinePage can use it without re-saving
        saved_key = keyring.get_password(self.APP, "llm_api_key") or ""
        self._state.llm_api_key = saved_key

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _setup_ui(self) -> None:
        """Build the page layout."""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title = QLabel("Settings")
        title.setObjectName("title")
        title.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 16pt; font-weight: 600;")
        subtitle = QLabel("Configure defaults and LLM credentials")
        subtitle.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12pt;")
        header.addWidget(title)
        header.addWidget(subtitle)
        header.addStretch()
        main_layout.addLayout(header)

        # --- LLM Configuration group ---
        llm_group = QGroupBox("LLM Configuration")
        llm_group.setStyleSheet(self._group_style())
        llm_layout = QFormLayout(llm_group)
        llm_layout.setContentsMargins(16, 24, 16, 12)
        llm_layout.setSpacing(8)

        # Provider dropdown
        self.provider_combo = QComboBox()
        self.provider_combo.addItems([
            "openai",
            "anthropic",
            "ollama",
            "passthrough",
        ])
        self.provider_combo.setCurrentText("openai")
        self.provider_combo.currentTextChanged.connect(self._on_provider_changed)
        llm_layout.addRow("Provider:", self.provider_combo)

        # Model input
        self.model_input = QLineEdit("gpt-4o")
        self.model_input.setPlaceholderText("e.g. gpt-4o, claude-3-5-sonnet-20241022")
        llm_layout.addRow("Model:", self.model_input)

        # API base URL
        self.api_base_input = QLineEdit()
        self.api_base_input.setPlaceholderText("https://api.openai.com/v1")
        llm_layout.addRow("API Base URL:", self.api_base_input)

        # API key
        self.api_key_input = QLineEdit()
        self.api_key_input.setPlaceholderText("sk-...")
        self.api_key_input.setEchoMode(QLineEdit.Password)
        llm_layout.addRow("API Key:", self.api_key_input)

        main_layout.addWidget(llm_group)

        # --- Dependencies group ---
        deps_group = QGroupBox("Dependencies")
        deps_group.setStyleSheet(self._group_style())
        deps_layout = QVBoxLayout(deps_group)
        deps_layout.setContentsMargins(16, 24, 16, 12)
        deps_layout.setSpacing(8)

        # Dependencies header row: title + Check All button
        deps_header = QHBoxLayout()
        deps_title = QLabel("External tool status")
        deps_title.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        deps_header.addWidget(deps_title)
        deps_header.addStretch()

        self.check_all_btn = QPushButton("Check All")
        self.check_all_btn.setFixedWidth(90)
        self.check_all_btn.setCursor(Qt.PointingHandCursor)
        self.check_all_btn.clicked.connect(self._check_dependencies)
        deps_header.addWidget(self.check_all_btn)
        deps_layout.addLayout(deps_header)

        # Tool rows: store widgets for later status updates
        # Structure: {tool_id: {"dot": QLabel, "text": QLabel, "path": QLabel, "btn": QPushButton}}
        self._dep_widgets: dict[str, dict] = {}

        for tool_id, tool_name, tool_desc in self.DEPENDENCIES:
            row = self._make_dep_row(tool_id, tool_name, tool_desc)
            deps_layout.addLayout(row)

        # Separator
        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"background-color: {BORDER};")
        sep.setFixedHeight(1)
        deps_layout.addWidget(sep)

        # Bottom actions: Install All Missing + progress log
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)

        self.install_all_btn = QPushButton("Install All Missing")
        self.install_all_btn.setObjectName("primary")
        self.install_all_btn.setCursor(Qt.PointingHandCursor)
        self.install_all_btn.clicked.connect(self._install_all_missing)
        bottom_row.addWidget(self.install_all_btn)

        self.progress_log = QTextEdit()
        self.progress_log.setReadOnly(True)
        self.progress_log.setMaximumHeight(100)
        self.progress_log.setStyleSheet(f"""
            QTextEdit {{
                background-color: {BG_RAISED};
                border: 1px solid {BORDER};
                border-radius: 6px;
                color: {TEXT_SECONDARY};
                font-family: Consolas, monospace;
                font-size: 12pt;
                padding: 6px;
            }}
        """)
        bottom_row.addWidget(self.progress_log, 1)

        deps_layout.addLayout(bottom_row)
        main_layout.addWidget(deps_group)

        # --- Defaults group ---
        defaults_group = QGroupBox("Default Values")
        defaults_group.setStyleSheet(self._group_style())
        defaults_layout = QFormLayout(defaults_group)
        defaults_layout.setContentsMargins(16, 24, 16, 12)
        defaults_layout.setSpacing(8)

        # Output dir default
        out_row = QHBoxLayout()
        self.out_path_label = QLabel("./out")
        self.out_path_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        self.out_browse_btn = QPushButton("Browse...")
        self.out_browse_btn.setFixedWidth(100)
        self.out_browse_btn.clicked.connect(self._browse_out_dir)
        out_row.addWidget(self.out_path_label, 1)
        out_row.addWidget(self.out_browse_btn)
        defaults_layout.addRow("Output directory:", out_row)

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
        defaults_layout.addRow("Default timeout:", self.timeout_spin)

        main_layout.addWidget(defaults_group)

        # --- About group ---
        about_group = QGroupBox("About")
        about_group.setStyleSheet(self._group_style())
        about_layout = QVBoxLayout(about_group)
        about_layout.setContentsMargins(16, 24, 16, 12)
        about_layout.setSpacing(4)

        about_name = QLabel("Sigil — Python Obfuscation Stripper")
        about_name.setObjectName("title")
        about_name.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 10pt; font-weight: 600;")
        about_version = QLabel("v1.0.0")
        about_version.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        about_desc = QLabel(
            "Strip obfuscation layers from Python files with optional LLM cleanup. "
            "Currently supports generic Python stripper; .NET and PyArmor pillars "
            "planned for v2."
        )
        about_desc.setWordWrap(True)
        about_desc.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        about_desc.setMaximumWidth(500)

        about_layout.addWidget(about_name)
        about_layout.addWidget(about_version)
        about_layout.addWidget(about_desc)

        main_layout.addWidget(about_group)

        # Save button at the bottom
        button_row = QHBoxLayout()
        button_row.addStretch()

        self.save_btn = QPushButton("Save Settings")
        self.save_btn.setObjectName("primary")
        self.save_btn.clicked.connect(self._save_settings)

        button_row.addWidget(self.save_btn)
        main_layout.addLayout(button_row)

        main_layout.addStretch()

    def _make_dep_row(self, tool_id: str, tool_name: str, tool_desc: str) -> QHBoxLayout:
        """Build a single dependency row and store its widgets."""
        row = QHBoxLayout()
        row.setSpacing(8)

        # Status dot + text
        dot_label, status_text = _status_label("missing", self)
        dot_label.setFixedSize(16, 16)

        # Name + description
        info_col = QVBoxLayout()
        info_col.setSpacing(1)

        name_label = QLabel(tool_name)
        name_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 12pt; font-weight: 500;")

        desc_label = QLabel(tool_desc)
        desc_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12pt;")

        info_col.addWidget(name_label)
        info_col.addWidget(desc_label)

        # Path / version info (muted)
        path_label = QLabel("")
        path_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12pt; font-family: Consolas, monospace;")
        path_label.setWordWrap(False)

        # Spacer
        row.addWidget(dot_label)
        row.addLayout(info_col)
        row.addWidget(path_label, 1)

        # Install / Reinstall button
        install_btn = QPushButton("Install")
        install_btn.setFixedWidth(80)
        install_btn.setCursor(Qt.PointingHandCursor)
        install_btn.clicked.connect(lambda _, tid=tool_id, tname=tool_name: self._install_single(tid, tname))

        row.addWidget(install_btn)

        # Cache widgets for later status updates
        self._dep_widgets[tool_id] = {
            "dot":    dot_label,
            "status": status_text,
            "path":   path_label,
            "btn":    install_btn,
        }

        return row

    # ------------------------------------------------------------------
    # Theme helpers
    # ------------------------------------------------------------------
    def _group_style(self) -> str:
        return f"""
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
        """

    def _apply_theme(self) -> None:
        """Global QSS handles all theming — no per-page overrides needed."""
        self.setStyleSheet("")

    # ------------------------------------------------------------------
    # Provider / save / load
    # ------------------------------------------------------------------
    def _on_provider_changed(self, provider: str) -> None:
        """Auto-fill model and base URL when provider changes."""
        defaults = {
            "openai":     ("gpt-4o",  "https://api.openai.com/v1"),
            "anthropic":  ("claude-3-5-sonnet-20241022", "https://api.anthropic.com"),
            "ollama":     ("llama3.1", "http://localhost:11434"),
            "passthrough": ("", ""),
        }
        if provider in defaults:
            model, base = defaults[provider]
            if not self.model_input.text() or self.model_input.placeholderText():
                self.model_input.setText(model)
            if not self.api_base_input.text():
                self.api_base_input.setText(base)

    def _browse_out_dir(self) -> None:
        """Browse for output directory."""
        current = self.out_path_label.text()
        path = QFileDialog.getExistingDirectory(
            self,
            "Select Default Output Directory",
            current,
        )
        if path:
            self.out_path_label.setText(path)
            self.out_path_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 10pt;")

    def _load_settings(self) -> None:
        """Load settings from persistent storage."""
        self.provider_combo.setCurrentText(
            self._settings.value("llm/provider", "openai", str)
        )
        self.model_input.setText(
            self._settings.value("llm/model", "gpt-4o", str)
        )
        self.api_base_input.setText(
            self._settings.value("llm/api_base", "", str)
        )
        self.api_key_input.setText(
            keyring.get_password(self.APP, "llm_api_key") or ""
        )
        self.out_path_label.setText(
            self._settings.value("defaults/out_dir", "./out", str)
        )
        self.timeout_spin.setValue(
            self._settings.value("defaults/timeout", 120, int)
        )

    def _save_settings(self) -> None:
        """Save settings to persistent storage and emit signal."""
        self._settings.setValue("llm/provider", self.provider_combo.currentText())
        self._settings.setValue("llm/model", self.model_input.text())
        self._settings.setValue("llm/api_base", self.api_base_input.text())
        self._settings.setValue("defaults/out_dir", self.out_path_label.text())
        self._settings.setValue("defaults/timeout", self.timeout_spin.value())
        self._settings.sync()

        # Store API key in OS keyring instead of plaintext QSettings
        if self.api_key_input.text():
            keyring.set_password(self.APP, "llm_api_key", self.api_key_input.text())
        else:
            try:
                keyring.delete_password(self.APP, "llm_api_key")
            except keyring.errors.PasswordDeleteError:
                pass

        # Emit signal with current settings
        self.settings_changed.emit({
            "llm_provider": self.provider_combo.currentText(),
            "llm_model":    self.model_input.text(),
            "api_base":     self.api_base_input.text(),
            "api_key":      self.api_key_input.text(),
            "out_dir":      self.out_path_label.text(),
            "timeout":      self.timeout_spin.value(),
        })

        # Visual confirmation
        self.save_btn.setText("Saved!")
        from PySide6.QtCore import QTimer
        QTimer.singleShot(1500, lambda: self.save_btn.setText("Save Settings"))

    # ------------------------------------------------------------------
    # Dependency checking & display
    # ------------------------------------------------------------------
    def _check_dependencies(self) -> None:
        """Run DependencyChecker.check_all() and update all status widgets."""
        try:
            checker = DependencyChecker()
            results = checker.check_all()
        except Exception as exc:
            self._log(f"[Check Error] {exc}")
            return

        for tool_id in self._dep_widgets:
            result = results.get(tool_id, {})
            self._update_dep_widget(tool_id, result)

        self._log("[OK] Dependency check complete.")

    def _update_dep_widget(self, tool_id: str, result: dict) -> None:
        """Refresh a single tool's status widgets from a check result dict."""
        widgets = self._dep_widgets.get(tool_id)
        if not widgets:
            return

        found = result.get("found", False)
        path  = result.get("path", "")
        version = result.get("version", "")

        # Rebuild dot + status text
        dot  = widgets["dot"]
        status = widgets["status"]
        # Replace the old status QLabel with a fresh one by reparenting
        # We update in-place instead: recolor the existing dot pixmap via the helper
        dot_label, status_label = _status_label("found" if found else "missing", self)
        dot_label.setFixedSize(16, 16)
        # Replace the pixmap on the existing label
        dot.setPixmap(dot_label.pixmap())
        # Update status text
        status.setText(status_label.text())
        status.setStyleSheet(status_label.styleSheet())

        # Path / version
        path_label = widgets["path"]
        if found:
            info = version if version else path
            path_label.setText(info)
        else:
            path_label.setText("Not in PATH")

        # Button label
        btn = widgets["btn"]
        btn.setText("Reinstall" if found else "Install")

    def _log(self, msg: str) -> None:
        """Append a timestamped line to the progress log."""
        from datetime import datetime
        ts = datetime.now().strftime("%H:%M:%S")
        self.progress_log.append(f"[{ts}] {msg}")
        # Scroll to bottom
        scroll = self.progress_log.verticalScrollBar()
        scroll.setValue(scroll.maximum())

    # ------------------------------------------------------------------
    # Installation
    # ------------------------------------------------------------------
    def _install_single(self, tool_id: str, tool_name: str) -> None:
        """Install or reinstall a single dependency in the background."""
        self._log(f"Installing {tool_name}...")
        self.install_all_btn.setEnabled(False)
        self.check_all_btn.setEnabled(False)

        # For single installs we reuse the same worker pattern but just log one tool
        def single_progress(line: str) -> None:
            self._log(line)

        def single_done(_: dict) -> None:
            self._check_dependencies()
            self.install_all_btn.setEnabled(True)
            self.check_all_btn.setEnabled(True)

        self._run_install_worker(on_progress=single_progress, on_done=single_done)

    def _install_all_missing(self) -> None:
        """Install all missing dependencies in a background thread."""
        self._log("Starting install of all missing dependencies...")
        self.install_all_btn.setEnabled(False)
        self.check_all_btn.setEnabled(False)

        def on_done(_: dict) -> None:
            self._check_dependencies()
            self.install_all_btn.setEnabled(True)
            self.check_all_btn.setEnabled(True)
            self._log("Install complete.")

        self._run_install_worker(on_progress=self._log, on_done=on_done)

    def _run_install_worker(
        self,
        on_progress: callable,
        on_done: callable,
    ) -> None:
        """Launch or continue the install worker thread."""
        # Stop any existing worker
        if self._install_worker is not None and self._install_worker.isRunning():
            self._install_worker.terminate()
            self._install_worker.wait()

        worker = InstallWorker()
        worker.progress.connect(on_progress)
        worker.finished.connect(on_done)
        worker.finished.connect(worker.deleteLater)
        self._install_worker = worker
        worker.start()
