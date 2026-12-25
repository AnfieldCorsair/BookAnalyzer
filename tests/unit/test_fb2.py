"""FB2: парсер, zip-вариант, обложка, интеграция с чтением и библиотекой."""

import pytest
from fb2_sample import make_fb2_bytes, make_fb2_zip_bytes

from book_analyzer.core import (
    BookRecord,
    Fb2Error,
    build_record,
    is_fb2_bytes,
    iter_book_files,
    parse_fb2,
    read_book_bytes,
    read_book_full_detailed,
)

JPEG_BYTES = b"\xff\xd8\xff\xe0fake-jpeg-payload"


def test_parse_fb2_meta_and_chapters():
    book = parse_fb2(make_fb2_bytes(cover_jpeg=JPEG_BYTES))
    assert book.title == "Тестовая книга ФБ2"
    assert book.author == "Иван Петров"
    assert book.cover == (JPEG_BYTES, "image/jpeg")
    assert [c.title for c in book.chapters] == ["Глава 1", "Глава вторая"]
    assert book.chapters[0].chapter_id == "s1"
    first = book.chapters[0].content
    assert "Эпиграф главы." in first
    assert "Химик сказал сигнал громко." in first
    # Вложенная секция — строкой-заголовком внутри главы родителя.
    assert "Подраздел" in first
    assert "Вложенный текст подраздела." in first


def test_parse_fb2_zip_and_detection():
    zipped = make_fb2_zip_bytes()
    assert is_fb2_bytes(zipped)
    book = parse_fb2(zipped)
    assert book.title == "Тестовая книга ФБ2"
    assert len(book.chapters) == 2
    assert is_fb2_bytes(make_fb2_bytes())
    assert not is_fb2_bytes(b"plain text, not xml")
    assert read_book_bytes(zipped).startswith("Глава 1")


def test_parse_fb2_errors():
    with pytest.raises(Fb2Error):
        parse_fb2("не fb2 вовсе".encode())
    with pytest.raises(Fb2Error):
        parse_fb2(b"<root><body/></root>")
    with pytest.raises(Fb2Error):
        parse_fb2(b"<FictionBook><body/></FictionBook>")


def test_read_book_full_detailed_fb2(tmp_path):
    path = tmp_path / "book.fb2"
    path.write_bytes(make_fb2_bytes(cover_jpeg=JPEG_BYTES))
    loaded = read_book_full_detailed(path)
    assert loaded.format == "fb2"
    assert loaded.title == "Тестовая книга ФБ2"
    assert loaded.author == "Иван Петров"
    assert loaded.cover == (JPEG_BYTES, "image/jpeg")
    assert loaded.chapters is not None and len(loaded.chapters) == 2


def test_library_format_fb2_and_iter_includes_zip(tmp_path):
    record = build_record(
        book_id="x", path="/books/a.fb2.zip", title="Книга", format="fb2"
    )
    assert BookRecord.from_dict(record.to_dict()).format == "fb2"
    (tmp_path / "a.fb2").write_bytes(make_fb2_bytes())
    (tmp_path / "b.fb2.zip").write_bytes(make_fb2_zip_bytes())
    (tmp_path / "c.txt").write_text("текст", encoding="utf-8")
    names = [p.name for p in iter_book_files(tmp_path)]
    assert names == ["a.fb2", "b.fb2.zip", "c.txt"]
