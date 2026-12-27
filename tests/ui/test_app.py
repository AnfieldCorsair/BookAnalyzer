"""CLI-точки входа приложения: --version и сборка окна."""

from PySide6.QtWidgets import QApplication

import book_analyzer
from book_analyzer.app import create_app, main


def test_main_version_flag(capsys):
    assert main(["--version"]) == 0
    out = capsys.readouterr().out
    assert out.strip() == f"BookAnalyzer {book_analyzer.__version__}"


def test_create_app_builds_main_window(qtbot):
    app, window = create_app(["BookAnalyzer"])
    assert isinstance(app, QApplication)
    # Заголовок окна — шестое место сверки версии (тест версии в unit
    # проверяет файлы; здесь — живой формат строки заголовка).
    assert f"BookAnalyzer {book_analyzer.__version__}" in window.windowTitle()
    qtbot.addWidget(window)
    assert window.objectName() == "mainWindow"


def test_setup_logging_writes_file_and_is_idempotent(tmp_path, monkeypatch):
    # rc1-fix-1: журнал в файл рядом с конфигом; повторные вызовы не плодят хендлеры.
    import logging

    import book_analyzer.app as app_module

    root = logging.getLogger()
    before_handlers = list(root.handlers)
    before_level = root.level
    monkeypatch.setattr(app_module, "_LOGGING_CONFIGURED", False)
    added = []
    try:
        first = app_module.setup_logging(tmp_path)
        added = [h for h in root.handlers if h not in before_handlers]
        second = app_module.setup_logging(tmp_path)
        assert first == second == tmp_path / "bookanalyzer.log"
        assert len([h for h in root.handlers if h not in before_handlers]) == 1
        logging.getLogger("book_analyzer.test").warning("маркер-строка")
        for handler in added:
            handler.flush()
        assert "маркер-строка" in first.read_text(encoding="utf-8")
    finally:
        for handler in added:
            root.removeHandler(handler)
            handler.close()
        root.setLevel(before_level)


def test_excepthook_logs_dialogues_and_chains(monkeypatch, caplog):
    # rc1-fix-1: непойманное исключение — трейс в лог, диалог, старый хук следом.
    import logging
    import sys

    import book_analyzer.app as app_module

    chained = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: chained.append(args))
    monkeypatch.setattr(app_module, "_EXCEPTHOOK_INSTALLED", False)
    dialogs = []

    class _FakeMessageBox:
        @staticmethod
        def critical(*args, **kwargs):
            dialogs.append(args)

    monkeypatch.setattr(app_module, "QMessageBox", _FakeMessageBox)
    app_module._install_excepthook()

    with caplog.at_level(logging.ERROR, logger="book_analyzer.app"):
        sys.excepthook(ValueError, ValueError("boom"), None)

    assert dialogs and "boom" in dialogs[0][2]
    assert chained  # исходный хук вызван после обработки
    assert "Непойманное исключение" in caplog.text
