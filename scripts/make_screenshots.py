#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Снять скриншоты PySide6-интерфейса в docs/screenshots/ (headless).

Использование (дисплей не нужен, по умолчанию выставляется offscreen):

    python scripts/make_screenshots.py

На чистом Linux нужны системные библиотеки Qt (libGL/libEGL/libxkbcommon),
в CI они ставятся apt-шагом UI-job'а.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from PySide6.QtWidgets import QApplication

from book_analyzer.config import ConfigManager
from book_analyzer.ui.main_window import MainWindow

DEMO_TEXT = """Преамбула автора про Химика и Сигнал.
Глава 1
- Привет, мир! - сказал Химик. - Я пришёл, чтобы проверить текст на ошибки.
Он сказал «да» громко и ушёл в дальний угол комнаты думать о жизни.
Глава 2
Химик молчал. Сигнала не было, сигнал дважды сигнал прозвучал в тишине.
Длинное предложение которое точно станет самым длинным в этой тестовой книге.
Глава 3
Финал. Слова повторяются снова и снова для проверки повторов мама мыла раму мама.
"""

OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "screenshots"


def grab(widget, name: str) -> Path:
    app.processEvents()
    widget.show()
    widget.resize(widget.size())  # зафиксировать геометрию перед захватом
    app.processEvents()
    pixmap = widget.grab()
    path = OUT_DIR / name
    pixmap.save(str(path))
    print(f"saved {path} ({pixmap.width()}x{pixmap.height()})")
    return path


def main() -> int:
    global app
    app = QApplication(sys.argv)
    app.setApplicationName("BookAnalyzer")

    with tempfile.TemporaryDirectory() as tmp:
        config = ConfigManager(Path(tmp) / "config.json")
        window = MainWindow(config)
        window.load_text(DEMO_TEXT, "demo.txt")
        window.resize(760, 760)

        OUT_DIR.mkdir(parents=True, exist_ok=True)
        grab(window, "main-window.png")

        window.resize(1100, 750)  # читалка — страница того же окна
        reader = window.open_reader()
        if reader is not None:
            reader.load_chapter(1)
            reader.search_edit.setText("Химик")
            reader.search_in_chapter()
            grab(reader, "reader.png")
            # Панель оформления «Aa» поверх обычной читалки.
            reader.typography_button.setChecked(True)
            grab(reader, "reader-typography.png")
            reader.typography_button.setChecked(False)
            # Выделение с заметкой + панель заметок.
            from PySide6.QtGui import QTextCursor

            found = reader.text_area.document().find(
                "Химик", QTextCursor(reader.text_area.document())
            )
            if not found.isNull():
                reader.text_area.setTextCursor(found)
                reader.create_annotation_from_selection(
                    color="green", note="Пример заметки к слову «Химик»."
                )
                # Свернуть выделение, чтобы был виден именно цвет аннотации.
                collapsed = QTextCursor(found)
                collapsed.setPosition(found.position())
                reader.text_area.setTextCursor(collapsed)
                reader.text_area.setExtraSelections([])  # убрать жёлтый поиск
            reader.annotations_button.setChecked(True)
            grab(reader, "reader-annotations.png")
            reader.annotations_button.setChecked(False)
            # Непрерывный режим: все главы одной лентой.
            reader.continuous_mode_button.click()
            reader.load_chapter(1)
            grab(reader, "reader-continuous.png")
            reader.close()

        window.resize(900, 700)  # аналитика — страница того же окна
        analytics = window.open_analytics()
        if analytics is not None:
            analytics.tabs.setCurrentIndex(0)
            grab(analytics, "analytics-general.png")
            analytics.tabs.setCurrentIndex(1)
            grab(analytics, "analytics-words.png")
            analytics.close()

        from book_analyzer.ui.settings_dialog import SettingsDialog

        settings = SettingsDialog(config, window)
        grab(settings, "settings.png")
        settings.close()

    window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
