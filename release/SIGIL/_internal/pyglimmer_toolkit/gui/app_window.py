"""
MainWindow — Primary application window for Majestic Sigil.
"""
from PySide6.QtWidgets import (
    QMainWindow,
    QTabWidget,
    QStatusBar,
    QMessageBox,
)
from PySide6.QtCore import Qt
from .app_state import get_state


class MainWindow(QMainWindow):
    """Main application window with tabbed interface."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Majestic Sigil — Python Deobfuscation Tool")
        self.setMinimumSize(1100, 750)
        self.resize(1400, 900)

        # Initialize state and connect signals
        self._state = get_state()
        self._setup_signal_connections()

        # Create central tab widget
        self._tab_widget = QTabWidget()
        self._tab_widget.setTabPosition(QTabWidget.TabPosition.North)
        self._tab_widget.setMovable(False)
        self.setCentralWidget(self._tab_widget)

        # Create status bar
        self._status_bar = QStatusBar()
        self.setStatusBar(self._status_bar)
        self._status_bar.showMessage("Ready")

        # Lazy-load and add pages
        self._setup_pages()

        # Wire settings page to AppState
        self._connect_settings()

    def _setup_signal_connections(self) -> None:
        """Connect AppState signals to UI updates."""
        self._state.status_message.connect(self._on_status_message)
        self._state.error_occurred.connect(self._on_error)
        self._state.operation_running.connect(self._on_operation_running)
        self._state.progress_updated.connect(self._on_progress)

    def _setup_pages(self) -> None:
        """Lazy-load and add all tab pages."""
        from .pages import DetectPage, PipelinePage, SettingsPage

        self._tab_widget.addTab(DetectPage(), "Detect")
        self._tab_widget.addTab(PipelinePage(), "Pipeline")
        self._tab_widget.addTab(SettingsPage(), "Settings")

    def _on_status_message(self, message: str) -> None:
        """Update status bar message."""
        self._status_bar.showMessage(message)

    def _on_error(self, error: str) -> None:
        """Show error dialog."""
        QMessageBox.critical(
            self,
            "Error",
            error,
            QMessageBox.StandardButton.Ok,
        )

    def _on_operation_running(self, running: bool) -> None:
        """Handle operation running state change."""
        if running:
            self._status_bar.showMessage("Operation in progress...")
        else:
            self._status_bar.showMessage("Ready")

    def _on_progress(self, value: float, message: str) -> None:
        """Update progress in status bar."""
        percent = int(value * 100)
        self._status_bar.showMessage(f"{message} ({percent}%)")

    def _connect_settings(self) -> None:
        """Wire SettingsPage signals to AppState."""
        settings_page = self._tab_widget.widget(2)  # Settings tab
        if settings_page is None:
            return
        settings_page.settings_changed.connect(self._on_settings_changed)

    def _on_settings_changed(self, settings: dict) -> None:
        """Apply settings changes to AppState."""
        if "llm_provider" in settings:
            self._state.llm_backend = settings["llm_provider"]
        if "llm_model" in settings:
            self._state.llm_model = settings["llm_model"]
        if "api_key" in settings:
            self._state.llm_api_key = settings["api_key"]
        if "api_base" in settings:
            # API base isn't a dedicated AppState property yet — store as part of model config
            pass
        if "api_key" in settings:
            # API key isn't a dedicated AppState property yet — store as part of model config
            pass
        if "out_dir" in settings:
            self._state.output_dir = settings["out_dir"]
        if "timeout" in settings:
            self._state.timeout = settings["timeout"]