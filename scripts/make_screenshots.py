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
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from book_analyzer import __version__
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


DEMO_TEXT_2 = """Тихий Дон
Глава 1
Дон течёт тихо, а казаки собираются у реки на рассвете.
Глава 2
Казаки молчат. Ветер несёт пыль с дальнего берега."""

_CONTAINER_XML = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OPF/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""

_OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>Электронная Книга</dc:title>
    <dc:creator>Автор Примеров</dc:creator>
  </metadata>
  <manifest>
    <item id="doc1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="cover-image" href="cover.jpg" media-type="image/jpeg" properties="cover-image"/>
  </manifest>
  <spine><itemref idref="doc1"/></spine>
</package>
"""

_CH1 = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Глава 1</title></head>
<body><h1>Глава 1</h1>
<p>Текст электронной книги про сигналы и химиков. Химик настраивал
прибор всю ночь, а сигнал всё не шёл — только короткие всполохи
на экране. «Сигнал нужен, — говорил он, — иначе зачем всё это?»</p>
<p>К утру прибор ожил: ровная линия, дважды по кругу, и где-то
вдалеке — ответ. Так начинается любая хорошая история про связь.</p>
</body></html>
"""


def _demo_cover_bytes() -> bytes:
    """Обложка демо-EPUB: заливка + название/автор — карточка не похожа на заглушку."""
    pixmap = QPixmap(300, 450)
    pixmap.fill(QColor("#336699"))
    painter = QPainter(pixmap)
    painter.fillRect(0, 300, 300, 150, QColor("#2a4d73"))
    painter.setPen(QColor("#ffffff"))
    title_font = QFont("Sans", 30, QFont.Weight.Bold)
    painter.setFont(title_font)
    painter.drawText(
        pixmap.rect(),
        Qt.AlignmentFlag.AlignCenter,
        "Электронная\nКнига",
    )
    author_font = QFont("Sans", 17)
    painter.setFont(author_font)
    painter.drawText(
        QPixmap.rect(pixmap).adjusted(0, 290, 0, 140),
        Qt.AlignmentFlag.AlignCenter,
        "Автор Примеров",
    )
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buffer, "JPG")
    return bytes(buffer.data())


def _write_demo_epub(path: Path) -> None:
    """Минимальный EPUB с обложкой — карточка библиотеки в кадре главного окна."""
    cover_bytes = _demo_cover_bytes()
    with zipfile.ZipFile(path, "w") as archive:
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        archive.writestr(info, "application/epub+zip")
        archive.writestr("META-INF/container.xml", _CONTAINER_XML)
        archive.writestr("OPF/content.opf", _OPF)
        archive.writestr("OPF/ch1.xhtml", _CH1)
        archive.writestr("OPF/cover.jpg", cover_bytes)


_DEMO_DOCX_BODY = """<?xml version="1.0" encoding="utf-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body>
<w:p><w:r><w:t>Отчёт по сигналам</w:t></w:r></w:p>
<w:p><w:r><w:t>Главный сигнал прозвучал дважды: сигнал утром и сигнал вечером.</w:t></w:r></w:p>
<w:tbl>
<w:tr><w:tc><w:p><w:r><w:t>Станция</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Отклик</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>Химик</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>сигнал принят</w:t></w:r></w:p></w:tc></w:tr>
</w:tbl>
<w:p><w:r><w:drawing/></w:r></w:p>
<w:p><w:r><w:t>Подпись к схеме: сигнал в каждом правом верхнем углу.</w:t></w:r></w:p>
</w:body></w:document>"""


def _write_demo_docx(path: Path) -> None:
    """Минимальный DOCX с таблицей и картинкой — кадр извлечённого документа."""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", _DEMO_DOCX_BODY)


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


def _tag_mismatch() -> str | None:
    """Ближайший git-тег против версии в коде; None — совпадают или тегов нет."""
    import subprocess

    try:
        result = subprocess.run(
            ["git", "describe", "--tags", "--abbrev=0"],
            cwd=Path(__file__).resolve().parent.parent,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    tag = result.stdout.strip().lstrip("v")
    if tag and tag != __version__:
        return f"git-тег {tag} не совпадает с версией в коде {__version__}"
    return None


def main() -> int:
    global app
    mismatch = _tag_mismatch()
    if mismatch:
        print(f"Скриншоты не сняты: {mismatch}", file=sys.stderr)
        return 2
    app = QApplication(sys.argv)
    app.setApplicationName("BookAnalyzer")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        config = ConfigManager(tmp_path / "config.json")
        window = MainWindow(config)
        expected_title = f"Анализатор текста — BookAnalyzer {__version__}"
        if window.windowTitle() != expected_title:
            print(
                f"Скриншоты не сняты: заголовок окна {window.windowTitle()!r} "
                f"не совпадает с ожидаемым {expected_title!r}",
                file=sys.stderr,
            )
            return 2
        # Реальные файлы: библиотека на главном окне — карточки с метаданными.
        demo_epub = tmp_path / "Электронная Книга.epub"
        _write_demo_epub(demo_epub)
        demo_two = tmp_path / "Тихий Дон.txt"
        demo_two.write_text(DEMO_TEXT_2, encoding="utf-8")
        demo_one = tmp_path / "Химик и Сигнал.txt"
        demo_one.write_text(DEMO_TEXT, encoding="utf-8")
        window.load_book(demo_epub)
        window.load_book(demo_two)
        window.load_book(demo_one)  # последняя — первой карточкой и в статистике
        config.save_bookmark(str(demo_two), 1, 0.5)  # прогресс на карточке «Тихий Дон»
        window._refresh_recent_books()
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
            # Непрерывный режим: лента ленивая — прыжок в последнюю главу
            # подгружает её текст, обратно возвращаемся для кадра.
            reader.continuous_mode_button.click()
            reader.load_chapter(3)
            reader.load_chapter(1)
            grab(reader, "reader-continuous.png")
            reader.close()

            # Настоящий EPUB: файл книги с обложкой грузится обычным путём,
            # глава — из spine, заметка поверх текста (кадр reader-epub.png).
            window.load_book(demo_epub)
            epub_reader = window.open_reader()
            if epub_reader is not None:
                found_epub = epub_reader.text_area.document().find(
                    "сигнал", QTextCursor(epub_reader.text_area.document())
                )
                if not found_epub.isNull():
                    epub_reader.text_area.setTextCursor(found_epub)
                    epub_reader.create_annotation_from_selection(
                        color="yellow", note="Сигнал — центральный образ книги."
                    )
                    collapsed_epub = QTextCursor(found_epub)
                    collapsed_epub.setPosition(found_epub.position())
                    epub_reader.text_area.setTextCursor(collapsed_epub)
                epub_reader.annotations_button.setChecked(True)
                grab(epub_reader, "reader-epub.png")
                epub_reader.annotations_button.setChecked(False)
                epub_reader.close()

        # Извлечённый документ: DOCX открывается в читалке обычным путём,
        # таблица свёрнута в строки, картинка — маркером (кадр #24).
        demo_docx = tmp_path / "Отчёт по сигналам.docx"
        _write_demo_docx(demo_docx)
        window.load_extracted_document(demo_docx)  # load_book понимает только txt/epub/fb2
        docx_reader = window.open_reader()
        if docx_reader is not None:
            grab(docx_reader, "reader-document.png")
            docx_reader.close()

        # Поиск по папке: фоновый потоковый поиск, ждём итоговый сигнал.
        import time

        folder_window = window.open_folder_search()
        folder_window.set_folder(tmp_path)
        folder_window.query_edit.setText("сигнал")
        finished = {"done": False}
        folder_window.search_finished.connect(
            lambda _result: finished.__setitem__("done", True)
        )
        folder_window.run_search()
        deadline = time.time() + 30
        while not finished["done"] and time.time() < deadline:
            app.processEvents()
        grab(folder_window, "folder-search.png")
        folder_window.close()

        window.resize(900, 700)  # аналитика — страница того же окна
        analytics = window.open_analytics()
        if analytics is not None:
            analytics.tabs.setCurrentIndex(0)
            grab(analytics, "analytics-general.png")
            analytics.tabs.setCurrentIndex(1)
            grab(analytics, "analytics-words.png")
            analytics.close()

        # Страница статистики чтения (#27): седим демо-журнал за последние дни —
        # серия, законченная книга и теплокарта в кадре.
        from datetime import date as _date
        from datetime import datetime as _datetime
        from datetime import time as _time
        from datetime import timedelta as _timedelta

        from book_analyzer.core import ReadingSegment, ReadingSession

        def _demo_segment(day, start_min, dur_min, chapter, w_from, w_to):
            start = _datetime.combine(day, _time(19, 0)) + _timedelta(minutes=start_min)
            return ReadingSegment(
                chapter_index=chapter,
                started_at=start.isoformat(),
                ended_at=(start + _timedelta(minutes=dur_min)).isoformat(),
                word_from=w_from,
                word_to=w_to,
            )

        def _demo_session(sid, book, title, segments):
            return ReadingSession(
                id=sid,
                book_id=book,
                path=f"/demo/{book}.txt",
                title=title,
                started_at=segments[0].started_at,
                ended_at=segments[-1].ended_at,
                book_words=1000,
                chapter_count=3,
                segments=tuple(segments),
            )

        today_demo = _date.today()
        store = window._reading_store
        store.append_session(
            _demo_session(
                "demo-today",
                "demoa",
                "Химик и Сигнал",
                [
                    _demo_segment(today_demo, 0, 25, 2, 700, 990),
                    _demo_segment(today_demo, 30, 15, 2, 990, 1000),
                ],
            )
        )
        store.append_session(
            _demo_session(
                "demo-yesterday",
                "demoa",
                "Химик и Сигнал",
                [_demo_segment(today_demo - _timedelta(days=1), 0, 30, 1, 300, 600)],
            )
        )
        store.append_session(
            _demo_session(
                "demo-before",
                "demob",
                "Тихий Дон",
                [
                    _demo_segment(
                        today_demo - _timedelta(days=2), 0, 30, 0, 0, 200
                    )
                ],
            )
        )
        stats_window = window.open_reading_stats()
        window.resize(1000, 820)
        grab(stats_window, "reading-stats.png")
        stats_window.close()

        from book_analyzer.ui.settings_dialog import SettingsDialog

        settings = SettingsDialog(config, window)
        grab(settings, "settings.png")
        settings.close()

    window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
