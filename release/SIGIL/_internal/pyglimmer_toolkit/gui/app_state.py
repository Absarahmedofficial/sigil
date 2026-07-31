"""
AppState — Singleton state manager with PySide6 Signals for Majestic Sigil.
"""
from PySide6.QtCore import QObject, Signal


class AppState(QObject):
    """Central application state with reactive signals."""

    # Configuration signals
    target_changed = Signal(str)
    output_dir_changed = Signal(str)
    decompiler_path_changed = Signal(str)
    llm_backend_changed = Signal(str)
    llm_model_changed = Signal(str)
    llm_api_key_changed = Signal(str)
    send_to_cloud_changed = Signal(bool)
    timeout_changed = Signal(int)
    force_kind_changed = Signal(str)

    # Operation signals
    operation_running = Signal(bool)
    progress_updated = Signal(float, str)
    log_append = Signal(str)

    # Result signals
    detect_result = Signal(dict)
    strip_result = Signal(dict)
    error_occurred = Signal(str)
    status_message = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._target = ""
        self._output_dir = ""
        self._decompiler_path = ""
        self._llm_backend = "openai"
        self._llm_model = "gpt-4o"
        self._llm_api_key = ""
        self._send_to_cloud = False
        self._timeout = 120
        self._force_kind = "auto"

    # Target
    @property
    def target(self) -> str:
        return self._target

    @target.setter
    def target(self, value: str) -> None:
        self._target = value
        self.target_changed.emit(value)

    # Output directory
    @property
    def output_dir(self) -> str:
        return self._output_dir

    @output_dir.setter
    def output_dir(self, value: str) -> None:
        self._output_dir = value
        self.output_dir_changed.emit(value)

    # Decompiler path
    @property
    def decompiler_path(self) -> str:
        return self._decompiler_path

    @decompiler_path.setter
    def decompiler_path(self, value: str) -> None:
        self._decompiler_path = value
        self.decompiler_path_changed.emit(value)

    # LLM backend
    @property
    def llm_backend(self) -> str:
        return self._llm_backend

    @llm_backend.setter
    def llm_backend(self, value: str) -> None:
        self._llm_backend = value
        self.llm_backend_changed.emit(value)

    # LLM model
    @property
    def llm_model(self) -> str:
        return self._llm_model

    @llm_model.setter
    def llm_model(self, value: str) -> None:
        self._llm_model = value
        self.llm_model_changed.emit(value)

    # LLM API key
    @property
    def llm_api_key(self) -> str:
        return self._llm_api_key

    @llm_api_key.setter
    def llm_api_key(self, value: str) -> None:
        self._llm_api_key = value
        self.llm_api_key_changed.emit(value)

    # Send to cloud
    @property
    def send_to_cloud(self) -> bool:
        return self._send_to_cloud

    @send_to_cloud.setter
    def send_to_cloud(self, value: bool) -> None:
        self._send_to_cloud = value
        self.send_to_cloud_changed.emit(value)

    # Timeout
    @property
    def timeout(self) -> int:
        return self._timeout

    @timeout.setter
    def timeout(self, value: int) -> None:
        self._timeout = value
        self.timeout_changed.emit(value)

    # Force kind
    @property
    def force_kind(self) -> str:
        return self._force_kind

    @force_kind.setter
    def force_kind(self, value: str) -> None:
        self._force_kind = value
        self.force_kind_changed.emit(value)


# Module-level singleton instance
_instance: AppState | None = None


def get_state() -> AppState:
    """Return the singleton AppState instance."""
    global _instance
    if _instance is None:
        _instance = AppState()
    return _instance