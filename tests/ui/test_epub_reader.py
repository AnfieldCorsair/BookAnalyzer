"""EPUB-книга в UI: загрузка, главы по spine в читалке, заметки, недавние."""

from epub_sample import make_epub_bytes, xhtml
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QMessageBox


def write_epub(tmp_path, name="demo.epub"):
    path = tmp_path / name
    path.write_bytes(
        make_epub_bytes(
            {
                "text/ch1.xhtml": xhtml(
                    "<h1>Глава 1. Химик</h1><p>Привет, мир! — сказал Химик.</p>"
                ),
                "text/ch2.xhtml": xhtml(
                    "<h2>Сигнала не было</h2><p>Сигнала не было, только тишина.</p>"
                ),
            },
            title="Книга про Химика",
        )
    )
    return path


def test_epub_loads_into_reader_with_spine_chapters(qtbot, main_window, tmp_path):
    path = write_epub(tmp_path)
    assert main_window.load_book(str(path)) is True
    assert main_window.filename_label.text() == "demo.epub"

    reader = main_window.open_reader()
    assert reader is not None
    assert [c.title for c in reader.chapters] == [
        "Глава 1. Химик",
        "Сигнала не было",
    ]
    reader.load_chapter(1)
    assert "тишина" in reader.text_area.document().toPlainText()
    # Заголовок главы не дублируется первой строкой тела.
    assert reader.chapters[1].content.startswith("Сигнала не было, только")


def test_epub_annotation_and_bookmark_roundtrip(qtbot, main_window, tmp_path):
    path = write_epub(tmp_path)
    assert main_window.load_book(str(path)) is True
    reader = main_window.open_reader()
    assert reader is not None
    reader.load_chapter(1)
    start = reader.chapters[1].content.index("тишина")
    cursor = QTextCursor(reader.text_area.document())
    cursor.setPosition(reader._doc_position(1, start))
    cursor.setPosition(reader._doc_position(1, start + 6), QTextCursor.KeepAnchor)
    reader.text_area.setTextCursor(cursor)
    annotation = reader.create_annotation_from_selection(note="важно")
    assert annotation is not None and annotation.chapter_index == 1

    reader.save_bookmark()
    resumed = main_window.open_bookmark()
    assert resumed is not None
    assert next(c.title for c in resumed.chapters) == "Глава 1. Химик"
    assert resumed.current_chapter_index == 1
    assert len(resumed.annotations_for_book()) == 1


def test_epub_recent_meta_counts_spine_chapters(main_window, tmp_path, config):
    path = write_epub(tmp_path)
    assert main_window.load_book(str(path)) is True
    meta = (config.get("book_meta") or {})[str(path)]
    assert meta["chapters"] == 2


def test_epub_analytics_uses_spine_chapters(qtbot, main_window, tmp_path):
    path = write_epub(tmp_path)
    assert main_window.load_book(str(path)) is True
    reader = main_window.open_reader()
    assert reader is not None
    reader_titles = [c.title for c in reader.chapters]
    analytics = main_window.open_analytics()
    assert analytics is not None
    assert [c.title for c in analytics._chapters] == reader_titles

    qtbot.waitUntil(lambda: analytics._bundle_state == "ready", timeout=10000)
    analytics.tabs.setCurrentIndex(2)  # «Предложения» — колонка главы
    sentence_chapters = {
        analytics.sentences_table.item(r, 1).text()
        for r in range(analytics.sentences_table.rowCount())
    }
    assert sentence_chapters  # топ длинных предложений непуст
    assert sentence_chapters <= set(reader_titles)

    analytics.tabs.setCurrentIndex(4)  # «Герои» группирует подсчёты по главам
    analytics.heroes_edit.setText("Химик, Сигнала")
    with qtbot.waitSignal(analytics.heroes_ready, timeout=5000):
        analytics.heroes_run_button.click()
    rows = {
        analytics.heroes_table.item(r, 0).text(): (
            analytics.heroes_table.item(r, 1).text(),
            analytics.heroes_table.item(r, 2).text(),
        )
        for r in range(analytics.heroes_table.rowCount())
    }
    assert rows == {
        "Глава 1. Химик": ("1", "0"),
        "Сигнала не было": ("0", "1"),
    }


def test_epub_jump_to_annotation_in_first_chars_of_chapter(
    qtbot, main_window, tmp_path
):
    """Фокус: header_len EPUB-главы и переход к цитате в начале тела."""
    path = write_epub(tmp_path)
    assert main_window.load_book(str(path)) is True
    reader = main_window.open_reader()
    assert reader is not None
    reader.load_chapter(1)
    title = reader.chapters[1].title
    assert reader._header_len(1) == len(title) + 2

    cursor = QTextCursor(reader.text_area.document())
    cursor.setPosition(reader._doc_position(1, 0))
    cursor.setPosition(reader._doc_position(1, 7), QTextCursor.KeepAnchor)
    reader.text_area.setTextCursor(cursor)
    annotation = reader.create_annotation_from_selection()
    assert annotation is not None and annotation.quote == "Сигнала"

    reader.load_chapter(0)
    assert reader.jump_to_annotation(annotation.id) is True
    assert reader.current_chapter_index == 1
    assert reader.text_area.textCursor().selectedText() == "Сигнала"


def test_epub_annotation_follows_chapter_id_after_spine_reorder(
    qtbot, main_window, tmp_path
):
    """Реэкспорт с переупорядоченным spine: заметка находит главу по id."""
    docs = {
        "text/ch1.xhtml": xhtml("<h1>Глава 1. Химик</h1><p>Химик дома.</p>"),
        "text/ch2.xhtml": xhtml(
            "<h2>Сигнала не было</h2><p>Сигнала не было, только тишина.</p>"
        ),
    }
    path = tmp_path / "demo.epub"
    path.write_bytes(make_epub_bytes(docs, spine_order=["text/ch1.xhtml", "text/ch2.xhtml"]))
    assert main_window.load_book(str(path)) is True
    reader = main_window.open_reader()
    assert reader is not None
    reader.load_chapter(1)
    start = reader.chapters[1].content.index("тишина")
    cursor = QTextCursor(reader.text_area.document())
    cursor.setPosition(reader._doc_position(1, start))
    cursor.setPosition(reader._doc_position(1, start + 6), QTextCursor.KeepAnchor)
    reader.text_area.setTextCursor(cursor)
    annotation = reader.create_annotation_from_selection()
    assert annotation is not None and annotation.chapter_index == 1

    # Тот же файл по тому же пути, но главы поменялись местами в spine.
    path.write_bytes(
        make_epub_bytes(docs, spine_order=["text/ch2.xhtml", "text/ch1.xhtml"])
    )
    assert main_window.load_book(str(path)) is True
    reopened = main_window.open_reader()
    assert reopened is not None
    assert next(c.title for c in reopened.chapters) == "Сигнала не было"
    assert reopened.jump_to_annotation(annotation.id) is True
    assert reopened.current_chapter_index == 0  # глава нашлась по chapter_id
    assert reopened.text_area.textCursor().selectedText() == "тишина"


def test_epub_analytics_cache_reused_for_same_book(qtbot, main_window, tmp_path):
    path = write_epub(tmp_path)
    assert main_window.load_book(str(path)) is True
    first = main_window.open_analytics()
    assert first is not None
    first.tabs.setCurrentIndex(4)
    first.heroes_edit.setText("Химик")
    with qtbot.waitSignal(first.heroes_ready, timeout=5000):
        first.heroes_run_button.click()
    assert first.heroes_table.rowCount() == 2

    first.back_button.click()
    second = main_window.open_analytics()
    assert second is first  # виджет из кэша, вкладки не пересчитываются
    assert second.heroes_table.rowCount() == 2


def test_analytics_groups_micro_chapters(qtbot, main_window, config):
    from book_analyzer.core.models import Chapter
    from book_analyzer.ui.analytics_window import AnalyticsWindow

    chapters = [
        Chapter(f"Абзац {i}", f"текст {i} про Химика", chapter_id=f"p{i}.xhtml")
        for i in range(1, 251)
    ]
    window = AnalyticsWindow(None, "текст", config, chapters=chapters)
    qtbot.addWidget(window)
    assert len(window._chapters) == 50
    assert window._chapters[0].title == "Главы 1–5"
    assert window._chapters[-1].title == "Главы 246–250"


def test_broken_epub_shows_error_and_loads_nothing(
    qtbot, main_window, tmp_path, monkeypatch
):
    errors = []
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        staticmethod(lambda *args, **kwargs: errors.append(args) or None),
    )
    path = tmp_path / "broken.epub"
    path.write_bytes(b"PK not an archive")
    assert main_window.load_book(str(path)) is False
    assert errors
    assert main_window.text == ""


def test_reader_uses_extraction_spans_from_epub_load(qtbot, main_window, tmp_path):
    # #21: спаны из извлечения доезжают до читалки — глобальный поиск
    # атрибутирует совпадения без подстрочного поиска тел глав.
    path = write_epub(tmp_path)
    assert main_window.load_book(str(path)) is True
    reader = main_window.open_reader()
    assert reader is not None
    assert reader._extraction_spans is not None
    assert len(reader._extraction_spans) == len(reader.chapters)
    for chapter, (start, end) in zip(reader.chapters, reader._extraction_spans):
        assert reader._full_text[start:end] == chapter.content
    hits = reader.run_global_search("тишина")
    assert hits and hits[0].chapter_index == 1
