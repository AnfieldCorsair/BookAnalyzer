# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Точка входа PySide6-приложения BookAnalyzer."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

logger = logging.getLogger(__name__)

_LOGGING_CONFIGURED = False
_EXCEPTHOOK_INSTALLED = False


def setup_logging(log_dir: str | Path) -> Path:
    """Файловый журнал приложения (``bookanalyzer.log`` рядом с конфигом).

    В оконном exe консоли нет — без этого файла предупреждения сторов и
    трейсы теряются безвозвратно. Ротация 1 МБ × 2; файл создаётся при
    первой записи (``delay=True``). Идемпотентно в пределах процесса.
    """
    global _LOGGING_CONFIGURED
    directory = Path(log_dir)
    log_path = directory / "bookanalyzer.log"
    if _LOGGING_CONFIGURED:
        return log_path
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            log_path,
            maxBytes=1_000_000,
            backupCount=2,
            encoding="utf-8",
            delay=True,
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root = logging.getLogger()
        root.addHandler(handler)
        root.setLevel(logging.INFO)
        _LOGGING_CONFIGURED = True  # latch после успеха: при падении mkdir повтор возможен (R-5)
    except OSError as exc:  # папка конфига недоступна — приложение работает и без лога
        logger.warning("Не удалось настроить файловый журнал: %s", exc)
    return log_path


def _install_excepthook() -> None:
    """Непойманное исключение: трейс в журнал + диалог пользователю.

    Ставится только из ``main`` (не из ``create_app``): в тестах и smoke
    модальный диалог вместо падения превратился бы в зависание.
    """
    global _EXCEPTHOOK_INSTALLED
    if _EXCEPTHOOK_INSTALLED:
        return
    _EXCEPTHOOK_INSTALLED = True
    original_hook = sys.excepthook

    def hook(exc_type, exc_value, exc_tb) -> None:
        logger.exception("Непойманное исключение", exc_info=(exc_type, exc_value, exc_tb))
        if QApplication.instance() is not None:
            QMessageBox.critical(
                None,
                "Ошибка",
                f"Произошла ошибка:\n{exc_value}\n\n"
                "Подробности записаны в журнал bookanalyzer.log "
                "в папке настроек.",
            )
        original_hook(exc_type, exc_value, exc_tb)

    sys.excepthook = hook


from book_analyzer import __version__
from book_analyzer.config import ConfigManager, resolve_config_path
from book_analyzer.ui.fonts import ensure_fonts_registered
from book_analyzer.ui.main_window import MainWindow


def create_app(
    argv: list[str] | None = None, config_path: str | Path | None = None
) -> tuple[QApplication, MainWindow]:
    """Создать QApplication и главное окно (для тестов и ``main``).

    Конфиг берётся из платформенной папки (см. ``config.resolve_config_path``)
    с одноразовой миграцией старого `./config.json`; явный ``config_path``
    (тесты) отключает и папку пользователя, и миграцию.
    """
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("BookAnalyzer")
    app.setOrganizationName("AnfieldCorsair")
    # Журнал настраиваем ДО загрузки конфига: его предупреждение «битый
    # конфиг» — первое и самое важное, в оконном exe без лога оно теряется.
    log_dir = Path(config_path).parent if config_path is not None else resolve_config_path().parent
    setup_logging(log_dir)
    config = ConfigManager(config_path)
    # Встроенные + пользовательские шрифты — после создания QApplication.
    ensure_fonts_registered(config)
    window = MainWindow(config)
    return app, window


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--version" in args or "-V" in args:
        print(f"BookAnalyzer {__version__}")
        return 0

    if "--smoke-test" not in args:
        # В smoke/CI диалог на ошибке превратился бы в зависание процесса.
        _install_excepthook()
    app, window = create_app(["BookAnalyzer"])
    if "--smoke-test" in args:
        # Проверка собранного приложения без показа окна надолго (для CI/exe).
        window.show()
        app.processEvents()
        window.close()
        return 0

    # Позиционный аргумент — файл книги для открытия при старте
    # (``BookAnalyzer.exe book.txt``, будущие ассоциации файлов).
    positional = [arg for arg in args if not arg.startswith("-")]
    if positional:
        candidate = Path(positional[0])
        if candidate.is_file():
            window.load_book(candidate)

    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
