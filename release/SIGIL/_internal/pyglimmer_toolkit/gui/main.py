"""
Majestic Sigil GUI entry point.
"""
import sys
from PySide6.QtWidgets import QApplication
from .theme import QSS
from .app_window import MainWindow


def main() -> int:
    """Initialize and run the Majestic Sigil application."""
    app = QApplication(sys.argv)

    # Apply Fusion style first, then custom dark theme
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(True)
    app.setApplicationName("SIGIL")
    app.setApplicationVersion("2.0.0")

    # Apply the dark theme stylesheet
    app.setStyleSheet(QSS)

    # Create and show main window
    window = MainWindow()
    window.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())