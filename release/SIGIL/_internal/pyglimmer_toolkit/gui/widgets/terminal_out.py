# TerminalWidget — Terminal-style output with ANSI colors
import re
from PySide6.QtWidgets import QPlainTextEdit
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCharFormat, QFont

from ..theme import BG_BASE, TEXT_PRIMARY, ACCENT, WARNING, DANGER


class TerminalWidget(QPlainTextEdit):
    """Terminal-style output widget with ANSI color support."""

    # ANSI escape sequence regex
    _ANSI_RE = re.compile(r"\x1b\[([0-9;]*)m")

    # Map ANSI color codes to QColor
    _COLOR_MAP = {
        30: QColor("#7d8590"),   # black (muted)
        31: QColor("#f85149"),   # red
        32: QColor("#3fb950"),   # green
        33: QColor("#d29922"),   # yellow
        34: QColor("#58a6ff"),   # blue
        35: QColor("#bc8cff"),   # magenta
        36: QColor("#39c5cf"),   # cyan
        37: QColor("#e6edf3"),   # white
        90: QColor("#7d8590"),   # bright black
        91: QColor("#f85149"),   # bright red
        92: QColor("#3fb950"),   # bright green
        93: QColor("#d29922"),   # bright yellow
        94: QColor("#58a6ff"),   # bright blue
        95: QColor("#bc8cff"),   # bright magenta
        96: QColor("#39c5cf"),   # bright cyan
        97: QColor("#e6edf3"),   # bright white
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(1000)

        # Terminal styling
        self.setStyleSheet(f"""
        QPlainTextEdit {{
            background-color: {BG_BASE};
            color: {TEXT_PRIMARY};
            border: 1px solid #30363d;
            border-radius: 6px;
            padding: 8px;
            font-family: "Cascadia Code", "Consolas", monospace;
            font-size: 9pt;
        }}
        """)

    def append_line(self, text: str) -> None:
        """Append a line, stripping ANSI codes and using default color."""
        # Strip ANSI escape sequences
        clean = self._ANSI_RE.sub("", text)
        self.appendPlainText(clean)
        self._scroll_to_bottom()

    def append_html(self, html: str) -> None:
        """Append HTML content directly (preserves formatting)."""
        cursor = self.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        cursor.insertHtml(html + "<br>")
        self._scroll_to_bottom()

    def _scroll_to_bottom(self) -> None:
        """Auto-scroll to bottom after append."""
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _parse_ansi(self, text: str) -> list[tuple[str, QColor | None]]:
        """Parse ANSI-escaped text into (text, color) segments."""
        result = []
        last_end = 0
        current_color = None

        for match in self._ANSI_RE.finditer(text):
            # Text before this escape
            if match.start() > last_end:
                segment = text[last_end:match.start()]
                result.append((segment, current_color))

            # Parse the escape code
            codes = match.group(1)
            if codes == "0" or not codes:
                current_color = None  # reset
            else:
                for code in codes.split(";"):
                    try:
                        code_int = int(code)
                        if code_int in self._COLOR_MAP:
                            current_color = self._COLOR_MAP[code_int]
                        elif code_int == 1:
                            pass  # bold - would need font weight
                    except ValueError:
                        pass

            last_end = match.end()

        # Remaining text
        if last_end < len(text):
            result.append((text[last_end:], current_color))

        return result