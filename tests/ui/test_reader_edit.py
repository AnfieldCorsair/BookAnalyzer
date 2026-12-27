"""Редактирование txt (пост-бета): режим правок, фильтры вставки, сохранение."""

from pathlib import Path

import pytest
from PySide6.QtGui import QGuiApplication

from book_analyzer.core import PasteFilters
from book_analyzer.ui.reader_window import ReaderWindow

BOOK_TEXT = (
    "Глава 1\n"
    + "первое слово второе слово " * 40
    + "\nГлава 2\n"
    + "альфа бета гамма дельта " * 200
    + "\n"
)


@pytest.fixture()
def txt_book(main_window, tmp_path):
    path = tmp_path / "книга.txt"
    path.write_text(BOOK_TEXT, encoding="utf-8")
    assert main_window.load_book(str(path)) is True
    reader = main_window.open_reader()
    assert reader is not None
    return main_window, reader, path


def _insert_at_start(reader, text):
    cursor = reader.text_area.textCursor()
    cursor.setPosition(0)
    cursor.insertText(text)
    reader.text_area.setTextCursor(cursor)


def test_edit_button_only_for_editable_formats(qtbot, config, tmp_path, txt_book):
    _window, reader, _path = txt_book
    assert not reader.edit_button.isHidden()  # .txt с диска — кнопка есть

    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(b"PK\x03\x04")
    epub_reader = ReaderWindow(
        None, "Глава 1\nтекст", config, str(epub_path), book_format="epub"
    )
    qtbot.addWidget(epub_reader)
    assert epub_reader.edit_button.isHidden()  # epub — только чтение


def test_edit_mode_save_as_labeled_copy(txt_book):
    window, reader, path = txt_book
    reader._set_edit_mode(True)
    assert reader._editing
    assert not reader.text_area.isReadOnly()
    assert reader.text_area.toPlainText() == BOOK_TEXT

    _insert_at_start(reader, "ДОБАВКА ")
    assert reader.text_area.document().isModified()
    target = reader._save_edit_mode("copy", "правка 1")

    assert target == path.with_name("книга — правка 1.txt")
    assert target.read_text(encoding="utf-8").startswith("ДОБАВКА ")
    assert path.read_text(encoding="utf-8") == BOOK_TEXT  # оригинал цел
    assert not reader._editing
    # Сигнал перечитал книгу в главном окне: открыта копия.
    assert window._filepath == str(target)


def test_edit_overwrite_original(txt_book):
    window, reader, path = txt_book
    reader._set_edit_mode(True)
    cursor = reader.text_area.textCursor()
    cursor.setPosition(len(BOOK_TEXT))
    cursor.insertText("ДОБАВКА")
    reader.text_area.setTextCursor(cursor)

    target = reader._save_edit_mode("overwrite", "")

    assert target == path
    assert path.read_text(encoding="utf-8").endswith("ДОБАВКА")
    assert window._filepath == str(path)


def test_paste_with_filters_and_add_chapter(txt_book):
    _window, reader, _path = txt_book
    reader._set_edit_mode(True)
    QGuiApplication.clipboard().setText('сло-\nво "тест"')
    cursor = reader.text_area.textCursor()
    cursor.setPosition(len(BOOK_TEXT))  # в конец документа

    assert reader._paste_from_clipboard_with_filters(PasteFilters()) is True
    text = reader.text_area.toPlainText()
    assert 'слово «тест»' in text  # дефисный перенос склеен, кавычки типографские

    cursor = reader.text_area.textCursor()
    cursor.setPosition(len(text))
    reader.text_area.setTextCursor(cursor)
    reader._add_chapter_at_cursor("Глава 9", "тело главы")
    assert "Глава 9\n\nтело главы" in reader.text_area.toPlainText()
    assert reader.text_area.document().isModified()


def test_exit_edit_needs_confirmation_when_dirty(txt_book):
    _window, reader, _path = txt_book
    reader._set_edit_mode(True)
    _insert_at_start(reader, "грязь")

    reader._confirm_discard_edits = lambda: False  # передумал
    reader._set_edit_mode(False)
    assert reader._editing

    reader._confirm_discard_edits = lambda: True
    reader._set_edit_mode(False)
    assert not reader._editing
    assert reader.text_area.isReadOnly()


def test_exit_edit_clean_no_confirmation(txt_book):
    _window, reader, _path = txt_book
    reader._set_edit_mode(True)
    reader._confirm_discard_edits = lambda: (_ for _ in ()).throw(  # не должен зваться
        AssertionError("подтверждение при чистом документе не нужно")
    )
    reader._set_edit_mode(False)
    assert not reader._editing


def test_chapter_switch_blocked_while_editing(txt_book):
    _window, reader, _path = txt_book
    reader._set_edit_mode(True)
    reader.load_chapter(0)  # охрана: документ целиком не заменяется
    assert reader.text_area.toPlainText() == BOOK_TEXT


def test_paste_empty_clipboard_reports(txt_book):
    _window, reader, _path = txt_book
    reader._set_edit_mode(True)
    QGuiApplication.clipboard().setText("   ")
    assert reader._paste_from_clipboard_with_filters(PasteFilters()) is False
    assert Path(reader._filepath).read_text(encoding="utf-8") == BOOK_TEXT
