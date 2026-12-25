"""Точка входа PySide6-приложения BookAnalyzer."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from book_analyzer.config import ConfigManager
from book_analyzer.ui.main_window import MainWindow


def create_app(argv: list[str] | None = None) -> tuple[QApplication, MainWindow]:
    """Создать QApplication и главное окно (для тестов и ``main``)."""
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("BookAnalyzer")
    app.setOrganizationName("AnfieldCorsair")
    config = ConfigManager()
    window = MainWindow(config)
    return app, window


def main(argv: list[str] | None = None) -> int:
    app, window = create_app(argv)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
