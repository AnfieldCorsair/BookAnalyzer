"""Фикстуры UI-тестов: offscreen по умолчанию, конфиг во временном файле."""

import os

# До импорта PySide6: в CI и локально тесты не должны требовать дисплей.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from sample_data import SAMPLE_TEXT

from book_analyzer.config import ConfigManager
from book_analyzer.ui.main_window import MainWindow


@pytest.fixture()
def config(tmp_path):
    return ConfigManager(tmp_path / "config.json")


@pytest.fixture()
def main_window(qtbot, config):
    window = MainWindow(config)
    qtbot.addWidget(window)
    window.show()
    return window


@pytest.fixture()
def loaded_window(main_window):
    main_window.load_text(SAMPLE_TEXT, "books/demo.txt")
    return main_window
