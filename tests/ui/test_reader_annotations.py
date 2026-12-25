"""Заметки и выделения в читалке: создание, панель, переходы, экспорт."""

from PySide6.QtGui import QTextCursor
from sample_data import SAMPLE_TEXT


def open_sample_reader(loaded_window):
    reader = loaded_window.open_reader()
    assert reader is not None
    return reader


def select_quote(reader, chapter_index, quote):
    """Выделить цитату в главе программно (как пользователь мышью)."""
    chapter = reader.chapters[chapter_index]
    start = chapter.content.index(quote)
    header = len(chapter.title) + 2
    base = reader._doc_position(chapter_index, 0) if reader.reading_mode == "continuous" else header
    cursor = QTextCursor(reader.text_area.document())
    cursor.setPosition(base + start)
    cursor.setPosition(base + start + len(quote), QTextCursor.KeepAnchor)
    reader.text_area.setTextCursor(cursor)
    return start


def test_create_annotation_from_selection_applies_color(qtbot, loaded_window, config):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    start = select_quote(reader, 1, "Химик")

    annotation = reader.create_annotation_from_selection(color="green", note="герой")

    assert annotation is not None
    assert annotation.chapter_index == 1
    assert annotation.quote == "Химик"
    assert annotation.note == "герой"
    assert config.annotations_path.exists()
    stored = reader.annotations_for_book()
    assert [a.id for a in stored] == [annotation.id]

    header = len(reader.chapters[1].title) + 2
    probe = QTextCursor(reader.text_area.document())
    probe.setPosition(header + start + 1)
    assert probe.charFormat().background().color().name() == "#6a994e"


def test_create_without_selection_is_noop(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    assert reader.create_annotation_from_selection() is None
    assert reader.annotations_for_book() == []


def test_annotations_panel_lists_and_jumps(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "громко")
    annotation = reader.create_annotation_from_selection()
    assert annotation is not None

    reader.load_chapter(3)
    reader.annotations_button.click()
    assert reader.annotations_pane.isVisible()
    assert reader.annotations_list.count() == 1
    assert "громко" in reader.annotations_list.item(0).text()

    reader._on_annotation_item_clicked(reader.annotations_list.item(0))
    assert reader.current_chapter_index == 1
    assert reader.text_area.textCursor().selectedText() == "громко"


def test_update_note_and_remove(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    annotation = reader.create_annotation_from_selection()
    assert annotation is not None

    assert reader.update_annotation(annotation.id, note="важный персонаж") is True
    assert reader._annotations.get(annotation.id).note == "важный персонаж"
    assert reader.update_annotation("missing-id", note="x") is False

    assert reader.remove_annotation(annotation.id) is True
    assert reader.annotations_for_book() == []
    assert reader.annotations_list.count() == 0


def test_export_markdown_includes_quote_and_note(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    assert reader.create_annotation_from_selection(note="герой") is not None

    text = reader.export_annotations_markdown()
    assert "## Глава 1" in text
    assert "> Химик" in text or "Химик" in text
    assert "герой" in text
    assert SAMPLE_TEXT  # sanity фикстуры


def test_create_in_continuous_mode_maps_to_chapter(qtbot, loaded_window):
    loaded_window.load_text(SAMPLE_TEXT, "books/demo.txt")
    reader = open_sample_reader(loaded_window)
    reader.continuous_mode_button.click()
    qtbot.processEvents() if hasattr(qtbot, "processEvents") else None

    select_quote(reader, 2, "Сигнала")
    annotation = reader.create_annotation_from_selection(color="blue")

    assert annotation is not None
    assert annotation.chapter_index == 2
    assert annotation.quote == "Сигнала"
    assert annotation in reader.annotations_for_book()


def test_annotations_survive_reader_reopen(qtbot, loaded_window, config):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    assert reader.create_annotation_from_selection(note="заметка") is not None

    resumed = loaded_window.open_reader()
    assert resumed is not None
    assert len(resumed.annotations_for_book()) == 1
    assert resumed.annotations_for_book()[0].note == "заметка"
