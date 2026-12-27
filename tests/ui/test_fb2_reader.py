"""FB2 в читалке и библиотеке: загрузка, главы по секциям, карточка с обложкой."""

from fb2_sample import make_fb2_bytes, make_fb2_zip_bytes
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QPixmap


def _jpeg_bytes() -> bytes:
    pixmap = QPixmap(30, 40)
    pixmap.fill(QColor("#336699"))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert pixmap.save(buffer, "JPG")
    return bytes(buffer.data())


def test_load_fb2_book_into_reader_and_library(main_window, tmp_path):
    book = tmp_path / "book.fb2"
    book.write_bytes(make_fb2_bytes(cover_jpeg=_jpeg_bytes()))

    assert main_window.load_book(book) is True
    reader = main_window.open_reader()

    assert reader is not None
    assert [c.title for c in reader.chapters] == [
        "Глава 1",
        "Подраздел",
        "Глава вторая",
    ]  # #20: вложенная секция — своя глава
    assert "Химик сказал" in reader.chapters[0].content

    record = main_window.library_books()[0]
    assert record.format == "fb2"
    assert record.title == "Тестовая книга ФБ2"
    assert record.author == "Иван Петров"
    assert record.cover.endswith(".jpg")


def test_load_fb2_zip_into_reader(main_window, tmp_path):
    book = tmp_path / "book.fb2.zip"
    book.write_bytes(make_fb2_zip_bytes())

    assert main_window.load_book(book) is True
    reader = main_window.open_reader()

    assert reader is not None
    assert reader.chapters[2].title == "Глава вторая"
    assert main_window.library_books()[0].format == "fb2"
