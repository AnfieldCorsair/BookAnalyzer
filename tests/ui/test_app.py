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
