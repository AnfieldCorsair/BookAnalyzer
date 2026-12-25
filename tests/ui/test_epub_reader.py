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
    analytics = main_window.open_analytics()
    assert analytics is not None
    assert [c.title for c in analytics._chapters] == [
        "Глава 1. Химик",
        "Сигнала не было",
    ]

    analytics.tabs.setCurrentIndex(4)  # «Герои» группирует подсчёты по главам
    analytics.heroes_edit.setText("Химик, Сигнала")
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
