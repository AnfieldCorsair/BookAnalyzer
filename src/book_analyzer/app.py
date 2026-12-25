# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Точка входа PySide6-приложения BookAnalyzer."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from book_analyzer import __version__
from book_analyzer.config import ConfigManager
from book_analyzer.ui.fonts import ensure_fonts_registered
from book_analyzer.ui.main_window import MainWindow


def create_app(argv: list[str] | None = None) -> tuple[QApplication, MainWindow]:
    """Создать QApplication и главное окно (для тестов и ``main``).

    Конфиг берётся из платформенной папки (см. ``config.resolve_config_path``)
    с одноразовой миграцией старого `./config.json`.
    """
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("BookAnalyzer")
    app.setOrganizationName("AnfieldCorsair")
    config = ConfigManager()
    # Встроенные + пользовательские шрифты — после создания QApplication.
    ensure_fonts_registered(config)
    window = MainWindow(config)
    return app, window


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--version" in args or "-V" in args:
        print(f"BookAnalyzer {__version__}")
        return 0

    app, window = create_app(["BookAnalyzer"])
    if "--smoke-test" in args:
        # Проверка собранного приложения без показа окна надолго (для CI/exe).
        window.show()
        app.processEvents()
        window.close()
        return 0

    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
