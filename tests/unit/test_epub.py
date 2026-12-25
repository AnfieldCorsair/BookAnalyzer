"""EPUB: парсинг ядра (container/OPF/spine/XHTML) и интеграция с text_io."""

import pytest
from epub_sample import make_epub_bytes, xhtml

from book_analyzer.core.epub import EpubError, epub_to_text, is_epub_bytes, parse_epub
from book_analyzer.core.text_io import read_book_bytes, read_book_full

CHAPTER_ONE = xhtml(
    "<h1>Глава 1. Химик</h1><p>Привет, мир! — сказал <b>Химик</b>.</p>"
    "<p>Второй абзац с «кавычками».</p>",
    head_title="ignored head title",
)
CHAPTER_TWO = xhtml(
    "<h2>Сигнала не было</h2><p>Текст второй главы<br/>с разрывом строки.</p>"
    "<ul><li>первый пункт</li><li>второй пункт</li></ul>"
)


def sample_epub() -> bytes:
    return make_epub_bytes(
        {"text/ch1.xhtml": CHAPTER_ONE, "text/ch2.xhtml": CHAPTER_TWO},
        title="Книга про Химика",
        author="Анна Автор",
    )


def test_parse_epub_metadata_and_spine_chapters():
    book = parse_epub(sample_epub())
    assert book.title == "Книга про Химика"
    assert book.author == "Анна Автор"
    assert [c.title for c in book.chapters] == ["Глава 1. Химик", "Сигнала не было"]
    first, second = book.chapters
    assert "Привет, мир! — сказал Химик." in first.content  # инлайн-разметка снята
    assert "Второй абзац" in first.content
    assert first.content.splitlines()[0] != "Глава 1. Химик"  # без дубля заголовка
    assert "с разрывом строки" in second.content  # <br/> не склеил слова
    assert "первый пункт" in second.content and "второй пункт" in second.content


def test_parse_epub_spine_order_governs_not_manifest():
    data = make_epub_bytes(
        {"b.xhtml": CHAPTER_TWO, "a.xhtml": CHAPTER_ONE},
        spine_order=["a.xhtml", "b.xhtml"],
    )
    book = parse_epub(data)
    assert [c.title for c in book.chapters] == ["Глава 1. Химик", "Сигнала не было"]


def test_parse_epub_skips_non_linear_and_image_docs():
    nav = xhtml("<h1>Навигация</h1><p>ссылки оглавления</p>")
    cover = xhtml("<p>обложка</p>")
    data = make_epub_bytes(
        {"ch1.xhtml": CHAPTER_ONE, "nav.xhtml": nav, "cover.xhtml": cover},
        linear_no={"nav.xhtml"},
    )
    book = parse_epub(data)
    titles = [c.title for c in book.chapters]
    assert "Навигация" not in titles  # linear="no" пропускается
    assert "Глава 1. Химик" in titles


def test_parse_epub_title_fallbacks():
    untitled = xhtml("<p>Текст без заголовка.</p>", head_title="Из головы")
    bare = xhtml("<p>Совсем голый документ.</p>")
    data = make_epub_bytes({"a.xhtml": untitled, "b.xhtml": bare})
    book = parse_epub(data)
    assert book.chapters[0].title == "Из головы"  # <title> документа
    assert book.chapters[1].title == "Глава 2"  # авто-нумерация


def test_parse_epub_broken_xml_falls_back_to_tag_stripping():
    broken = "<html><body><h1>Битая глава</h1><p>Текст <b>без закрытия тегов"
    data = make_epub_bytes({"a.xhtml": broken})
    book = parse_epub(data)
    assert book.chapters[0].title == "Битая глава"
    assert "Текст без закрытия тегов" in book.chapters[0].content


def test_parse_epub_rejects_non_zip_and_zipless():
    assert not is_epub_bytes("обычный текст".encode())
    with pytest.raises(EpubError):
        parse_epub("обычный текст".encode())
    with pytest.raises(EpubError):
        parse_epub(b"PK not a real archive")
    with pytest.raises(EpubError):  # ZIP без container/OPF
        parse_epub(b"PK\x05\x06" + b"\x00" * 18)


def test_read_book_bytes_dispatches_by_magic_not_extension():
    assert "Химик" in read_book_bytes(sample_epub())
    assert read_book_bytes("Глава 1\nТекст.".encode()) == "Глава 1\nТекст."


def test_read_book_full_epub_and_txt(tmp_path):
    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(sample_epub())
    text, chapters = read_book_full(epub_path)
    assert chapters is not None and len(chapters) == 2
    assert text == epub_to_text(parse_epub(sample_epub()))

    txt_path = tmp_path / "book.txt"
    txt_path.write_text("Глава 1\nТекст.", encoding="utf-8")
    text, chapters = read_book_full(txt_path)
    assert chapters is None  # .txt режет читалка по keyword
    assert "Текст." in text


def test_epub_to_text_roundtrips_headings():
    text = epub_to_text(parse_epub(sample_epub()))
    assert text.startswith("Глава 1. Химик\n")
    assert "\nСигнала не было\n" in text
