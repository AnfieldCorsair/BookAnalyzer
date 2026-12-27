"""Диалог свойств книги (#56): поля, обложка, применение в главном окне."""

import struct
import zipfile
import zlib

from PySide6.QtWidgets import QDialog, QFileDialog

import book_analyzer.ui.book_properties_dialog as props_module
import book_analyzer.ui.main_window as main_module
from book_analyzer.core import build_record
from book_analyzer.ui.book_properties_dialog import BookPropertiesDialog


def _png_bytes() -> bytes:
    """Валидный PNG 1x1 (красный пиксель), собранный вручную."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(
            ">I", zlib.crc32(body) & 0xFFFFFFFF
        )

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00")  # фильтр 0 + пиксель RGB
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


PNG_BYTES = _png_bytes()
JPEG_BYTES = b"\xff\xd8\xff\xe0fake-jpeg-payload"


def _record(**overrides):
    params = {
        "book_id": "book1",
        "path": "/books/book1.epub",
        "title": "Выведенное название",
        "author": "Выведенный автор",
        "format": "epub",
        "cover": "book1.jpg",
    }
    params.update(overrides)
    return build_record(**params)


def _library_book(main_window, tmp_path):
    path = tmp_path / "книга.txt"
    path.write_text("Глава 1\nТекст книги для библиотеки.\n", encoding="utf-8")
    assert main_window.load_book(str(path)) is True
    record = main_window._library.find_by_path(str(path))
    assert record is not None
    return record, path


# --- диалог сам по себе ------------------------------------------------------


def test_dialog_shows_display_values_and_custom_semantics(qtbot):
    record = _record(custom_title="Моё название", custom_author="Мой автор")
    dialog = BookPropertiesDialog(record)
    qtbot.addWidget(dialog)
    assert dialog.title_edit.text() == "Моё название"
    assert dialog.author_edit.text() == "Мой автор"
    assert dialog.custom_title() == "Моё название"
    assert dialog.custom_author() == "Мой автор"

    dialog.title_edit.setText(record.title)  # совпало с выведенным — оверрайд снят
    assert dialog.custom_title() == ""
    dialog.author_edit.setText("   ")
    assert dialog.custom_author() == ""
    dialog.title_edit.setText("Совсем другое")
    assert dialog.custom_title() == "Совсем другое"


def test_dialog_reset_meta_restores_derived(qtbot):
    record = _record(custom_title="Моё", custom_author="Мой")
    dialog = BookPropertiesDialog(record)
    qtbot.addWidget(dialog)
    dialog.reset_meta_button.click()
    assert dialog.title_edit.text() == record.title
    assert dialog.author_edit.text() == record.author
    assert dialog.custom_title() == ""
    assert dialog.custom_author() == ""


def test_dialog_reset_cover_enabled_only_with_custom(qtbot):
    plain = BookPropertiesDialog(_record())
    qtbot.addWidget(plain)
    assert not plain.reset_cover_button.isEnabled()
    assert plain.cover_action() == ("keep", None)

    own = BookPropertiesDialog(_record(custom_cover="book1-custom.jpg"))
    qtbot.addWidget(own)
    assert own.reset_cover_button.isEnabled()
    own.reset_cover_button.click()
    assert own.cover_action() == ("clear", None)
    assert not own.reset_cover_button.isEnabled()


def test_dialog_choose_cover_sets_pending(qtbot, tmp_path, monkeypatch):
    cover_file = tmp_path / "обложка.png"
    cover_file.write_bytes(PNG_BYTES)
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(cover_file), ""))
    )
    warnings = []

    class _FakeMessageBox:
        @staticmethod
        def warning(*args, **kwargs):
            warnings.append(args)

    monkeypatch.setattr(props_module, "QMessageBox", _FakeMessageBox)
    dialog = BookPropertiesDialog(_record())
    qtbot.addWidget(dialog)
    dialog.choose_cover_button.click()

    assert warnings == []
    action, pending = dialog.cover_action()
    assert action == "set"
    assert pending is not None
    data, ext = pending
    assert data == PNG_BYTES
    assert ext == ".png"
    pixmap = dialog.cover_preview.pixmap()
    assert pixmap is not None and not pixmap.isNull()

    dialog.reset_cover_button.click()  # передумали до сохранения
    assert dialog.cover_action() == ("keep", None)


def test_dialog_choose_cover_rejects_non_image(qtbot, tmp_path, monkeypatch):
    fake = tmp_path / "обложка.png"
    fake.write_text("это не картинка", encoding="utf-8")
    monkeypatch.setattr(
        QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(fake), ""))
    )
    warnings = []

    class _FakeMessageBox:
        @staticmethod
        def warning(*args, **kwargs):
            warnings.append(args)

    monkeypatch.setattr(props_module, "QMessageBox", _FakeMessageBox)
    dialog = BookPropertiesDialog(_record())
    qtbot.addWidget(dialog)
    dialog.choose_cover_button.click()
    assert warnings
    assert dialog.cover_action() == ("keep", None)


# --- применение в главном окне -----------------------------------------------


class _FakePropertiesDialog:
    def __init__(self, record, cover_pixmap, fallback_pixmap, parent):
        self.record = record

    def exec(self):
        return QDialog.DialogCode.Accepted

    def custom_title(self):
        return "Новое название"

    def custom_author(self):
        return "Новый автор"

    def cover_action(self):
        return "keep", None


def test_edit_book_properties_applies_and_refreshes(main_window, tmp_path, monkeypatch):
    record, _path = _library_book(main_window, tmp_path)
    monkeypatch.setattr(main_module, "BookPropertiesDialog", _FakePropertiesDialog)

    main_window._edit_book_properties(record)

    updated = main_window._library.get(record.book_id)
    assert updated is not None
    assert updated.display_title == "Новое название"
    assert updated.display_author == "Новый автор"
    card_texts = [
        main_window.recent_books_list.item(row).text()
        for row in range(main_window.recent_books_list.count())
    ]
    assert any("Новое название" in text for text in card_texts)


def test_edit_book_properties_cancel_changes_nothing(main_window, tmp_path, monkeypatch):
    record, _path = _library_book(main_window, tmp_path)

    class RejectingDialog(_FakePropertiesDialog):
        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(main_module, "BookPropertiesDialog", RejectingDialog)
    main_window._edit_book_properties(record)
    unchanged = main_window._library.get(record.book_id)
    assert unchanged is not None
    assert unchanged.custom_title == ""
    assert unchanged.display_title == record.display_title


def test_custom_title_participates_in_library_search(main_window, tmp_path):
    record, _path = _library_book(main_window, tmp_path)
    main_window._library.set_custom_title(record.book_id, "ОсобоеНазвание")
    updated = main_window._library.get(record.book_id)
    assert updated is not None
    assert main_window._record_matches_query(updated, "особоеназвание", {})
    assert not main_window._record_matches_query(updated, "отсутствует", {})


def test_backup_includes_custom_cover(main_window, tmp_path):
    record, _path = _library_book(main_window, tmp_path)
    applied = main_window._library.set_custom_cover(record.book_id, JPEG_BYTES, ".jpg")
    assert applied is not None

    archive = tmp_path / "backup.zip"
    main_window.export_backup(archive)

    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
    assert f"covers/{applied.custom_cover}" in names  # члены архива с префиксом covers/
