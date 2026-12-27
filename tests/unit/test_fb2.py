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
    # #20: вложенная секция — своя глава следом за родительской (pre-order).
    assert [c.title for c in book.chapters] == ["Глава 1", "Подраздел", "Глава вторая"]
    assert book.chapters[0].chapter_id == "s1"
    first = book.chapters[0].content
    assert "Эпиграф главы." in first
    assert "Химик сказал сигнал громко." in first
    assert "Вложенный текст подраздела." not in first
    assert "Вложенный текст подраздела." in book.chapters[1].content


def test_parse_fb2_zip_and_detection():
    zipped = make_fb2_zip_bytes()
    assert is_fb2_bytes(zipped)
    book = parse_fb2(zipped)
    assert book.title == "Тестовая книга ФБ2"
    assert len(book.chapters) == 3  # с вложенным «Подразделом» (#20)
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
    assert loaded.chapters is not None and len(loaded.chapters) == 3


def test_library_format_fb2_and_iter_includes_zip(tmp_path):
    record = build_record(book_id="x", path="/books/a.fb2.zip", title="Книга", format="fb2")
    assert BookRecord.from_dict(record.to_dict()).format == "fb2"
    (tmp_path / "a.fb2").write_bytes(make_fb2_bytes())
    (tmp_path / "b.fb2.zip").write_bytes(make_fb2_zip_bytes())
    (tmp_path / "c.txt").write_text("текст", encoding="utf-8")
    names = [p.name for p in iter_book_files(tmp_path)]
    assert names == ["a.fb2", "b.fb2.zip", "c.txt"]


# --- #20: кодировки, notes-body, вложенность, ZIP-матч, fallback обложки -----


def _fb2_text(**kwargs) -> str:
    return make_fb2_bytes(**kwargs).decode("utf-8")


def test_parse_fb2_utf16_utf32_variants():
    text = _fb2_text()
    for encoding in ("utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be"):
        raw = text.encode(encoding)
        assert is_fb2_bytes(raw), encoding
        book = parse_fb2(raw)
        assert book.title == "Тестовая книга ФБ2", encoding
        assert next(c.title for c in book.chapters) == "Глава 1", encoding


def test_parse_fb2_windows1251_declaration():
    text = _fb2_text().replace('encoding="utf-8"', 'encoding="windows-1251"')
    raw = text.encode("cp1251")
    assert is_fb2_bytes(raw)
    book = parse_fb2(raw)
    assert book.title == "Тестовая книга ФБ2"
    assert "Химик сказал сигнал громко." in book.chapters[0].content


def _custom_fb2(bodies: str, *, extra: str = "") -> bytes:
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">
  <description><title-info><book-title>Кастомная</book-title></title-info></description>
  {bodies}
  {extra}
</FictionBook>"""
    return xml.encode("utf-8")


def test_notes_body_skipped_and_main_body_named_main_kept():
    bodies = """
  <body name="main">
    <section><title><p>Основная глава</p></title><p>Текст основы.</p></section>
  </body>
  <body name="notes">
    <section><title><p>Комментарий читателя</p></title><p>Заметка на полях.</p></section>
  </body>"""
    book = parse_fb2(_custom_fb2(bodies))
    assert [c.title for c in book.chapters] == ["Основная глава"]
    assert "Заметка на полях" not in book.chapters[0].content


def test_only_notes_fallback_also_skips_notes():
    # Нестандарт: единственное тело именовано нестандартно, есть ещё notes.
    bodies = """
  <body name="book">
    <section><title><p>Глава</p></title><p>Текст.</p></section>
  </body>
  <body name="notes">
    <section><title><p>Заметка</p></title><p>Шум.</p></section>
  </body>"""
    book = parse_fb2(_custom_fb2(bodies))
    assert [c.title for c in book.chapters] == ["Глава"]


def test_deeply_nested_sections_flatten_preorder():
    bodies = """
  <body>
    <section id="a"><title><p>Раздел А</p></title><p>Текст А.</p>
      <section id="b"><title><p>Раздел Б</p></title><p>Текст Б.</p>
        <section id="c"><title><p>Раздел В</p></title><p>Текст В.</p></section>
      </section>
      <section><title><p>Раздел Б2</p></title><p>Текст Б2.</p></section>
    </section>
    <section><title><p>Раздел Г</p></title><p>Текст Г.</p></section>
  </body>"""
    book = parse_fb2(_custom_fb2(bodies))
    assert [c.title for c in book.chapters] == [
        "Раздел А",
        "Раздел Б",
        "Раздел В",
        "Раздел Б2",
        "Раздел Г",
    ]
    assert [c.chapter_id for c in book.chapters] == ["a", "b", "c", "", ""]
    assert "Текст В." in book.chapters[2].content
    assert "Текст В." not in book.chapters[0].content


def test_section_container_without_own_text_yields_no_chapter():
    bodies = """
  <body>
    <section><title><p>Пустой контейнер</p></title>
      <section><title><p>Внутри</p></title><p>Текст внутри.</p></section>
    </section>
  </body>"""
    book = parse_fb2(_custom_fb2(bodies))
    assert [c.title for c in book.chapters] == ["Внутри"]


def test_fb2_zip_prefers_member_matching_title_info():
    import zipfile
    from io import BytesIO

    # Большой ложный кандидат с чужим названием и маленький настоящий,
    # чьё имя файла совпадает с его title-info.
    decoy = _fb2_text(title="Совершенно другая книга")
    decoy = decoy.replace("Химик сказал сигнал громко.", "Химик сказал сигнал громко. " * 400)
    real = make_fb2_bytes(title="Нужная Книга")
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("big-decoy.fb2", decoy)
        archive.writestr("нужная книга.fb2", real)
    zipped = buffer.getvalue()

    assert is_fb2_bytes(zipped)
    book = parse_fb2(zipped)
    assert book.title == "Нужная Книга"


def test_fb2_zip_without_name_match_falls_back_to_largest():
    import zipfile
    from io import BytesIO

    small = _fb2_text(title="Маленькая")
    big = _fb2_text(title="Большая книга")
    big = big.replace("Химик сказал сигнал громко.", "Химик сказал сигнал громко. " * 200)
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("one.fb2", small)
        archive.writestr("two.fb2", big)
    book = parse_fb2(buffer.getvalue())
    assert book.title == "Большая книга"


def test_cover_fallback_to_first_image_binary():
    import base64
    import re

    text = _fb2_text(cover_jpeg=JPEG_BYTES)
    # Убираем coverpage: обложка должна найтись по первому image/binary.
    text = re.sub(r"<coverpage>.*?</coverpage>", "", text)
    book = parse_fb2(text.encode("utf-8"))
    assert book.cover == (JPEG_BYTES, "image/jpeg")

    # И с битой ссылкой coverpage тоже работает fallback.
    text2 = _fb2_text(cover_jpeg=JPEG_BYTES).replace('l:href="#cov"', 'l:href="#missing"')
    book2 = parse_fb2(text2.encode("utf-8"))
    assert book2.cover == (JPEG_BYTES, "image/jpeg")
    assert base64.b64encode(JPEG_BYTES).decode() in text  # sanity: фикстура цела
