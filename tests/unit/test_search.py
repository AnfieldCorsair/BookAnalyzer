"""Волна C1: извлечение текста форматов и движок поиска (txt/epub/fb2/md/html/docx/odt/rtf)."""

import zipfile
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
from epub_sample import make_epub_bytes, xhtml
from fb2_sample import make_fb2_bytes, make_fb2_zip_bytes

from book_analyzer.core import (
    Chapter,
    ExtractError,
    classify_text_name,
    extract_document,
    is_supported_text_name,
    search_folder,
    search_in_book,
    search_in_text,
)

RTF_SAMPLE = (
    r"{\rtf1\ansi\ansicpg1251\deff0{\fonttbl{\f0 Arial;}}{\*\generator Test;}\f0 "
    r"\'cf\'f0\'e8\'e2\'e5\'f2 \'f1\'e8\'e3\'ed\'e0\'eb\par "
    r"\u1057?ig\tab end\par}"
)


def _zip_bytes(members: dict[str, str]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _docx_bytes(paragraphs: list[str]) -> bytes:
    body = "".join(
        f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in paragraphs
    )
    xml = (
        '<?xml version="1.0"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    return _zip_bytes({"word/document.xml": xml})


def _odt_bytes(paragraphs: list[str]) -> bytes:
    body = "".join(f"<text:p>{escape(p)}</text:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        f"<office:body><office:text>{body}</office:text></office:body>"
        "</office:document-content>"
    )
    return _zip_bytes({"content.xml": xml})


def _epub_with_signal() -> bytes:
    return make_epub_bytes(
        {
            "ch1.xhtml": xhtml("<h1>Глава первая</h1><p>сигнал в epub</p>"),
            "ch2.xhtml": xhtml("<h1>Глава вторая</h1><p>сигнал ещё раз</p>"),
        }
    )


# ---------------------------------------------------------------------------
# Извлечение текста
# ---------------------------------------------------------------------------


def test_extract_txt_legacy_encoding_and_md():
    prose = "Глава 1\nСигнал звучал громко и ясно.\nОн сказал, что сигнал слышно всем.\n"
    doc = extract_document(prose.encode("cp1251"), "book.txt")
    assert doc.format == "txt"
    assert "Сигнал звучал" in doc.text
    md = extract_document("# Заголовок\nтекст сигнал\n".encode(), "notes.md")
    assert md.format == "md"
    assert md.text.startswith("# Заголовок")


def test_extract_epub_and_fb2_have_chapters():
    epub = extract_document(_epub_with_signal(), "book.epub")
    assert epub.format == "epub"
    assert epub.chapters is not None and len(epub.chapters) == 2
    assert epub.chapters[0].title == "Глава первая"
    fb2 = extract_document(make_fb2_bytes(), "book.fb2")
    assert fb2.format == "fb2" and fb2.title == "Тестовая книга ФБ2"
    zipped = extract_document(make_fb2_zip_bytes(), "book.fb2.zip")
    assert zipped.format == "fb2" and len(zipped.chapters or ()) == 3  # с вложенным «Подразделом» (#20)


def test_extract_html_docx_odt_rtf():
    html = (
        "<html><head><title>Секрет</title></head><body>"
        "<h1>Глава</h1><p>Сигнал &amp; шум</p>"
        "<script>сигнал в скрипте</script></body></html>"
    )
    doc = extract_document(html.encode(), "page.html")
    assert doc.format == "html"
    assert doc.text.splitlines() == ["Глава", "Сигнал & шум"]

    docx = extract_document(
        _docx_bytes(["Первый абзац сигнал", "Второй абзац"]), "doc.docx"
    )
    assert docx.format == "docx"
    assert docx.text == "Первый абзац сигнал\nВторой абзац"

    odt = extract_document(_odt_bytes(["Заголовок отчёта", "сигнал в odt"]), "doc.odt")
    assert odt.format == "odt"
    assert odt.text == "Заголовок отчёта\nсигнал в odt"

    rtf = extract_document(RTF_SAMPLE.encode("ascii"), "doc.rtf")
    assert rtf.format == "rtf"
    assert rtf.text == "Привет сигнал\nСig\tend"


def test_extract_html_encodings():
    # Короткий UTF-8 HTML прозовый детектор мог увести в CP1251 — разметка идёт строгим UTF-8.
    short = "<html><body><p>сигнал в html</p></body></html>"
    assert extract_document(short.encode(), "s.html").text == "сигнал в html"
    # А CP1251-HTML (старые сайты) строгий UTF-8 не берёт — работает fallback-детектор.
    legacy = (
        "<html><body><p>Он сказал, что сигнал был слышен всем, "
        "и это было сказано заранее, когда все были дома.</p></body></html>"
    )
    doc = extract_document(legacy.encode("cp1251"), "legacy.html")
    assert "сигнал был слышен" in doc.text


def test_extract_by_content_despite_wrong_name():
    # ZIP-форматы различаются по членам архива, а не по расширению.
    assert extract_document(_docx_bytes(["текст"]), "wrong.txt").format == "docx"
    assert extract_document(_odt_bytes(["текст"]), "wrong.txt").format == "odt"
    html = "<html><body><p>сигнал</p></body></html>".encode()
    assert extract_document(html, "noext").format == "html"


def test_extract_rejects_binary_and_broken():
    with pytest.raises(ExtractError):
        extract_document("сигнал".encode() + b"\x00bin", "junk.txt")
    with pytest.raises(ExtractError):
        extract_document(b"PK\x03\x04not a zip", "broken.docx")
    with pytest.raises(ExtractError):
        extract_document(b"plain text", "broken.epub")


def test_classify_names():
    assert classify_text_name("BOOK.FB2.ZIP") == "fb2"
    assert classify_text_name("a.DOCX") == "docx"
    assert classify_text_name("a.markdown") == "md"
    assert classify_text_name("a.exe") is None
    assert is_supported_text_name("x.odt")
    assert not is_supported_text_name("x.jpg")


# ---------------------------------------------------------------------------
# Поиск в тексте и книге
# ---------------------------------------------------------------------------


def test_search_in_text_modes():
    text = "Сигнал и сигнала, ещё сигнал"
    assert len(search_in_text(text, "сигнал")) == 3  # подстрока, без учёта регистра
    assert len(search_in_text(text, "сигнал", whole_word=True)) == 2
    assert [m.matched for m in search_in_text(text, "сигнал", case_sensitive=True)] == [
        "сигнал",
        "сигнал",
    ]
    assert len(search_in_text(text, "сигнал", limit=2)) == 2
    with pytest.raises(ValueError):
        search_in_text(text, "   ")


def test_search_in_book_maps_chapters_and_lines():
    chapters = [
        Chapter("Глава 1", "Один сигнал здесь."),
        Chapter("Глава 2", "И снова СИГНАЛ в конце."),
    ]
    text = "\n\n".join(f"{c.title}\n\n{c.content}" for c in chapters)
    hits = search_in_book(text, chapters, "сигнал")
    assert [(h.chapter_index, h.chapter_title, h.line_no) for h in hits] == [
        (0, "Глава 1", 3),
        (1, "Глава 2", 7),
    ]
    assert "сигнал" in hits[0].snippet.casefold()


# ---------------------------------------------------------------------------
# Поиск по папке
# ---------------------------------------------------------------------------


def _mixed_folder(tmp_path):
    (tmp_path / "a.txt").write_bytes(
        "Глава 1\nСигнал звучал громко.\nГлава 2\nТишина и снова сигнал.\n".encode(
            "cp1251"
        )
    )
    (tmp_path / "b.md").write_text("# Заметка\nЗдесь сигнал один.\n", encoding="utf-8")
    (tmp_path / "c.html").write_text(
        "<html><body><p>сигнал в html</p><script>сигнал в скрипте</script></body></html>",
        encoding="utf-8",
    )
    (tmp_path / "d.docx").write_bytes(_docx_bytes(["сигнал в docx"]))
    (tmp_path / "e.odt").write_bytes(_odt_bytes(["сигнал в odt"]))
    (tmp_path / "f.rtf").write_bytes(RTF_SAMPLE.encode("ascii"))
    (tmp_path / "book.epub").write_bytes(_epub_with_signal())
    (tmp_path / "book.fb2").write_bytes(make_fb2_bytes())
    (tmp_path / "junk.txt").write_bytes("сигнал".encode() + b"\x00bin")
    (tmp_path / "broken.docx").write_bytes(b"PK\x03\x04not a zip")
    (tmp_path / "ignored.bin").write_text("сигнал", encoding="utf-8")
    nested = tmp_path / "sub"
    nested.mkdir()
    (nested / "inner.txt").write_text("глубокий сигнал\n", encoding="utf-8")
    return tmp_path


def test_search_folder_mixed_formats(tmp_path):
    folder = _mixed_folder(tmp_path)
    result = search_folder(folder, "сигнал")
    by_name = {
        path.rsplit("/", 1)[-1] if "/" in path else path.rsplit("\\", 1)[-1]: count
        for path, count in result.file_counts.items()
    }
    assert by_name == {
        "a.txt": 2,
        "b.md": 1,
        "c.html": 1,
        "d.docx": 1,
        "e.odt": 1,
        "f.rtf": 1,
        "book.epub": 2,
        "book.fb2": 2,
        "inner.txt": 1,
    }
    assert result.total_matches == 12
    assert len(result.hits) == 12 and not result.truncated
    assert result.files_searched == 9
    error_names = {p.rsplit("/", 1)[-1] for p, _ in result.errors}
    assert error_names == {"junk.txt", "broken.docx"}

    fb2_hit = next(h for h in result.hits if h.file_path.endswith("book.fb2"))
    assert fb2_hit.chapter_title == "Глава 1" and fb2_hit.chapter_index == 0
    md_hit = next(h for h in result.hits if h.file_path.endswith("b.md"))
    assert md_hit.line_no == 2 and md_hit.chapter_title == "Заметка"  # заголовок # — глава MD
    txt_hit = next(h for h in result.hits if h.file_path.endswith("a.txt"))
    assert txt_hit.chapter_title == "Глава 1"
    assert all("сигнал" in h.snippet.casefold() for h in result.hits)


def test_search_folder_recursive_truncation_and_size(tmp_path):
    folder = _mixed_folder(tmp_path)
    flat = search_folder(folder, "сигнал", recursive=False)
    assert flat.total_matches == 11 and flat.files_searched == 8

    capped = search_folder(folder, "сигнал", max_hits=3)
    assert len(capped.hits) == 3 and capped.truncated
    assert capped.total_matches == 12
    assert sum(capped.file_counts.values()) == 12  # счётчики точны и при обрезке

    oversized = search_folder(folder, "сигнал", max_file_size=10)
    # #23: текстовые крупнее лимита ищутся потоково, zip-форматы — в ошибки.
    streamed = {path.rsplit("/", 1)[-1] for path in oversized.file_counts}
    assert {"a.txt", "b.md", "c.html", "inner.txt"} <= streamed
    # Потоковый HTML ищется по сырому markup: совпадение в <script> тоже видно.
    assert oversized.total_matches == 2 + 1 + 2 + 1  # без docx/odt/rtf/epub/fb2
    assert oversized.files_searched == 4
    too_big = {path.rsplit("/", 1)[-1] for path, msg in oversized.errors if "слишком большой" in msg}
    assert {"d.docx", "e.odt", "f.rtf", "book.epub", "book.fb2"} <= too_big


def test_extract_markdown_chapters_by_headings():
    md = (
        "Преамбула без заголовка.\n"
        "# Глава первая\n"
        "сигнал один\n"
        "### Подраздел\n"
        "текст подраздела\n"
        "# Глава вторая\n"
        "сигнал два\n"
    )
    doc = extract_document(md.encode(), "notes.md")
    assert doc.format == "md"
    assert doc.chapters is not None
    # #21: ### теперь тоже заголовок главы.
    assert [c.title for c in doc.chapters] == [
        "Вступление",
        "Глава первая",
        "Подраздел",
        "Глава вторая",
    ]
    assert doc.chapters[2].content == "текст подраздела"  # ### — своя глава (#21)
    assert extract_document(b"plain\ntext\n", "nohead.md").chapters is None


def test_search_folder_md_hit_has_chapter():
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "n.md").write_text(
            "Преамбула.\n# Глава окна\nсигнал строка\n", encoding="utf-8"
        )
        result = search_folder(tmp, "сигнал")
        assert result.total_matches == 1
        assert result.hits[0].chapter_title == "Глава окна"


# --- #21: ZIP-диспетч по членам, колонтитулы/сноски, HTML title, спаны ---------


def test_zip_dispatch_by_members_not_filename():
    epub_bytes = _epub_with_signal()
    docx_bytes = _docx_bytes(["Абзац из ворда"])
    odt_bytes = _odt_bytes(["Абзац из odt"])

    # Имена врут, члены архива — нет.
    assert extract_document(epub_bytes, "book.docx").format == "epub"
    assert extract_document(docx_bytes, "book.epub").format == "docx"
    assert extract_document(odt_bytes, "book.epub").format == "odt"
    assert extract_document(make_fb2_zip_bytes(), "book.docx").format == "fb2"
    # Без имени тоже распознаётся по содержимому.
    assert extract_document(epub_bytes, "archive").format == "epub"
    assert extract_document(docx_bytes, "").format == "docx"


def test_docx_headers_footers_and_footnotes_as_lines():
    body = (
        '<?xml version="1.0"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Основной текст</w:t></w:r></w:p></w:body></w:document>"
    )
    def part(text):
        return (
            '<?xml version="1.0"?>'
            '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:hdr>"
        )
    data = _zip_bytes(
        {
            "word/document.xml": body,
            "word/header1.xml": part("Шапка документа"),
            "word/footer1.xml": part("Подвал документа"),
            "word/footnotes.xml": part("Текст сноски"),
        }
    )
    doc = extract_document(data, "doc.docx")
    lines = doc.text.splitlines()
    assert lines[0] == "Основной текст"
    assert "Шапка документа" in lines
    assert "Подвал документа" in lines
    assert "Текст сноски" in lines


def test_odt_notes_as_separate_lines_not_inline():
    xml = (
        '<?xml version="1.0"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        "<office:body><office:text>"
        "<text:p>Основная строка"
        '<text:note text:id="ftn1" text:note-class="footnote">'
        '<text:note-citation>1</text:note-citation>'
        "<text:note-body><text:p>текст сноски</text:p></text:note-body>"
        "</text:note>"
        " с продолжением</text:p>"
        "</office:text></office:body></office:document-content>"
    )
    doc = extract_document(_zip_bytes({"content.xml": xml}), "doc.odt")
    lines = doc.text.splitlines()
    assert lines[0] == "Основная строка с продолжением"
    assert "текст сноски" in lines
    assert doc.text.count("текст сноски") == 1  # без дубля в основной строке


def test_html_title_from_head_into_metadata():
    html = (
        "<html><head><title>Секретный заголовок</title></head>"
        "<body><p>Тело страницы</p></body></html>"
    )
    doc = extract_document(html.encode(), "page.html")
    assert doc.title == "Секретный заголовок"
    assert "Секретный заголовок" not in doc.text
    # Распознавание по содержимому без расширения — тоже с title.
    sniffed = extract_document(html.encode(), "page")
    assert sniffed.format == "html" and sniffed.title == "Секретный заголовок"


def test_markdown_triple_hash_headings_and_spans():
    text = "Преамбула\n# Глава\nТекст один\n### Подраздел\nТекст подраздела\n"
    doc = extract_document(text.encode(), "notes.md")
    assert doc.chapters is not None and doc.chapter_spans is not None
    assert [c.title for c in doc.chapters] == ["Вступление", "Глава", "Подраздел"]
    for chapter, (start, end) in zip(doc.chapters, doc.chapter_spans):
        assert doc.text[start:end] == chapter.content, chapter.title


def test_extraction_spans_exact_for_epub_and_fb2():
    epub = extract_document(_epub_with_signal(), "book.epub")
    assert epub.chapter_spans is not None and epub.chapters is not None
    assert len(epub.chapter_spans) == len(epub.chapters)
    for chapter, (start, end) in zip(epub.chapters, epub.chapter_spans):
        assert epub.text[start:end] == chapter.content

    fb2 = extract_document(make_fb2_bytes(), "book.fb2")
    assert fb2.chapter_spans is not None and fb2.chapters is not None
    for chapter, (start, end) in zip(fb2.chapters, fb2.chapter_spans):
        assert fb2.text[start:end] == chapter.content


def test_search_in_book_with_extraction_spans_duplicate_bodies(tmp_path):
    epub_bytes = make_epub_bytes(
        {
            "a.xhtml": xhtml("<h1>Первая</h1><p>одинаковый текст</p>"),
            "b.xhtml": xhtml("<h1>Вторая</h1><p>одинаковый текст</p>"),
        }
    )
    (tmp_path / "dup.epub").write_bytes(epub_bytes)
    result = search_folder(tmp_path, "одинаковый")
    hits = [h for h in result.hits]
    assert [h.chapter_index for h in hits] == [0, 1]
    assert [h.chapter_title for h in hits] == ["Первая", "Вторая"]


# --- #22: постраничный поиск, точный счётчик, границы целого слова ------------


def test_search_in_book_paging_and_exact_count():
    from book_analyzer.core import count_in_book

    text = "сигнал " * 10
    chapters = [Chapter("Глава", text)]
    page1 = search_in_book(text, chapters, "сигнал", limit=3)
    page2 = search_in_book(text, chapters, "сигнал", limit=3, offset=3)
    page3 = search_in_book(text, chapters, "сигнал", limit=3, offset=9)
    assert [h.offset for h in page1] == [0, 7, 14]
    assert [h.offset for h in page2] == [21, 28, 35]
    assert [h.offset for h in page3] == [63]
    assert count_in_book(text, "сигнал") == 10
    assert count_in_book(text, "СИГНАЛ") == 10
    assert count_in_book(text, "СИГНАЛ", case_sensitive=True) == 0
    assert count_in_book(text, "сигна") == 10  # подстрока без whole_word
    assert count_in_book(text, "сигна", whole_word=True) == 0


def test_whole_word_boundaries_hyphens_apostrophes_unicode():
    def found(text, query):
        return len(search_in_text(text, query, whole_word=True))

    # Дефис и тире — границы слова: обе части составного слова находятся.
    assert found("мама-мыла раму", "мама") == 1
    assert found("мама-мыла", "мыла") == 1
    assert found("слово-слово", "слово") == 2
    assert found("слово-нибудь", "слово") == 1
    assert found("naïve—really", "naïve") == 1
    assert found("мама-мыла", "мама-мыла") == 1  # составное слово целиком

    # Апостроф внутри слова — часть слова; в конце запроса — допустим.
    assert found("don't do it", "don't") == 1
    assert found("words' end", "words'") == 1
    assert found("l'amour propre", "l'amour") == 1

    # Пунктуация вокруг слова границу не ломает.
    assert found("слово, другое. слово!", "слово") == 2
    assert found("«слово»", "слово") == 1
    assert found("(слово)", "слово") == 1

    # Буквы (в т.ч. не-ASCII), цифры и подчёркивание границу блокируют.
    assert found("подслово", "слово") == 0
    assert found("слово2", "слово") == 0
    assert found("_слово", "слово") == 0
    assert found("café au lait", "café") == 1
    assert found("caféine", "café") == 0
    assert found("приветствую", "привет") == 0

    # Без whole_word подстрока ищется как раньше.
    assert len(search_in_text("подслово", "слово")) == 1


# --- #23: потоковый поиск, отмена, таблицы/картинки, безопасный обход --------


def test_stream_search_match_straddling_chunk_boundary(tmp_path):
    from book_analyzer.core import search_folder
    from book_analyzer.core.search import _STREAM_CHUNK_BYTES

    # «сигнал» начинается за 3 байта до стыка чанков и продолжается дальше.
    head = b"a" * (_STREAM_CHUNK_BYTES - 3)
    body = head + "сигнал".encode() + b"b" * 1000 + b"\n"
    target = tmp_path / "straddle.txt"
    target.write_bytes(body)
    result = search_folder(tmp_path, "сигнал", max_file_size=1024)
    assert result.total_matches == 1  # ровно один: без потерь и дублей
    assert result.hits[0].offset == _STREAM_CHUNK_BYTES - 3


def test_stream_search_whole_word_at_boundary(tmp_path):
    from book_analyzer.core import search_folder
    from book_analyzer.core.search import _STREAM_CHUNK_BYTES

    # Слово целиком перед стыком: предыдущий символ (пробел) — в прошлом чанке.
    prefix = ("сигнал " + "x" * 100 + "\n").encode("utf-8")
    filler_len = _STREAM_CHUNK_BYTES - len(prefix) - 2  # «си» второго — в новом чанке
    body = prefix + b"y" * filler_len + " сигнал ".encode() + b"z" * 500
    (tmp_path / "bw.txt").write_bytes(body)
    whole = search_folder(tmp_path, "сигнал", whole_word=True, max_file_size=1024)
    assert whole.total_matches == 2
    # Заблокированное буквой слово на стыке не находится.
    blocked = prefix + b"y" * filler_len + "xсигнал ".encode() + b"z" * 500
    (tmp_path / "bw.txt").write_bytes(blocked)
    whole_blocked = search_folder(tmp_path, "сигнал", whole_word=True, max_file_size=1024)
    assert whole_blocked.total_matches == 1


def test_stream_search_cp1251_and_exact_count(tmp_path):
    from book_analyzer.core import search_folder

    text = "строка текста без совпадений\n" * 200 + "СИГНАЛ капсом\n" * 3
    (tmp_path / "cp.txt").write_bytes(text.encode("cp1251"))
    result = search_folder(tmp_path, "сигнал", max_file_size=10)
    assert result.total_matches == 3
    assert result.files_searched == 1


def test_search_folder_stream_events_and_cancel(tmp_path):
    from book_analyzer.core import (
        FolderFileResult,
        FolderSearchResult,
        FolderSearchStarted,
        search_folder_stream,
    )

    for index in range(4):
        (tmp_path / f"f{index}.txt").write_text("сигнал\n", encoding="utf-8")

    events = list(search_folder_stream(tmp_path, "сигнал"))
    # Первое событие — размер списка файлов (perf #13): UI не обходит папку сам.
    assert isinstance(events[0], FolderSearchStarted)
    assert events[0].total_files == 4
    file_events = [e for e in events if isinstance(e, FolderFileResult)]
    final = events[-1]
    assert isinstance(final, FolderSearchResult)
    assert len(file_events) == 4
    assert all(e.count == 1 and e.searched and not e.error for e in file_events)
    assert final.total_matches == 4 and not final.cancelled

    # Отмена после второго файла: частичный итог с cancelled=True.
    state = {"checks": 0}

    def cancel_after_two():
        state["checks"] += 1
        return state["checks"] > 4  # между файлами проверка дважды на файл

    events = list(search_folder_stream(tmp_path, "сигнал", cancel_check=cancel_after_two))
    final = events[-1]
    assert isinstance(final, FolderSearchResult)
    assert final.cancelled is True
    assert final.total_matches < 4
    assert sum(
        e.count for e in events if isinstance(e, FolderFileResult)
    ) == final.total_matches


def test_iter_searchable_files_skips_hidden_and_symlink_loops(tmp_path):
    import os

    from book_analyzer.core import iter_searchable_files

    (tmp_path / "visible.txt").write_text("сигнал", encoding="utf-8")
    hidden_dir = tmp_path / ".git"
    hidden_dir.mkdir()
    (hidden_dir / "secret.txt").write_text("сигнал", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "inner.txt").write_text("сигнал", encoding="utf-8")
    try:
        os.symlink(tmp_path, sub / "loop")
        os.symlink(sub, tmp_path / "linkdir")
    except (OSError, NotImplementedError):
        pass  # без симлинков — только проверка скрытых папок

    names = {p.name for p in iter_searchable_files(tmp_path)}
    assert names == {"visible.txt", "inner.txt"}
    # Глубина ограничена: с max_depth=0 вложенного нет.
    shallow = {p.name for p in iter_searchable_files(tmp_path, max_depth=0)}
    assert shallow == {"visible.txt"}


def test_docx_tables_and_image_marker():
    body = (
        '<?xml version="1.0"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>До таблицы</w:t></w:r></w:p>"
        "<w:tbl>"
        "<w:tr>"
        "<w:tc><w:p><w:r><w:t>Имя</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>Значение</w:t></w:r></w:p></w:tc>"
        "</w:tr>"
        "<w:tr>"
        "<w:tc><w:p><w:r><w:t>сигнал</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>42</w:t></w:r></w:p></w:tc>"
        "</w:tr>"
        "</w:tbl>"
        "<w:p><w:r><w:drawing/></w:r></w:p>"
        "<w:p><w:r><w:t>После таблицы</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    doc = extract_document(
        _zip_bytes({"word/document.xml": body}), "doc.docx"
    )
    lines = doc.text.splitlines()
    assert lines[0] == "До таблицы"
    assert "Имя | Значение" in lines  # строка таблицы — одна строка, как FB2
    assert "сигнал | 42" in lines
    assert "[изображение]" in lines  # маркер вместо молчаливой дыры
    assert lines[-1] == "После таблицы"
    assert doc.text.count("сигнал") == 1  # ячейка не дублируется абзацем


def test_odt_tables_and_image_marker():
    xml = (
        '<?xml version="1.0"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0">'
        "<office:body><office:text>"
        "<text:p>Введение</text:p>"
        "<table:table>"
        "<table:table-row>"
        "<table:table-cell><text:p>Колонка</text:p></table:table-cell>"
        "<table:table-cell><text:p>сигнал</text:p></table:table-cell>"
        "</table:table-row>"
        "</table:table>"
        '<text:p><draw:frame><draw:image/></draw:frame></text:p>'
        "<text:p>Заключение</text:p>"
        "</office:text></office:body></office:document-content>"
    )
    doc = extract_document(_zip_bytes({"content.xml": xml}), "doc.odt")
    lines = doc.text.splitlines()
    assert lines[0] == "Введение"
    assert "Колонка | сигнал" in lines
    assert "[изображение]" in lines
    assert lines[-1] == "Заключение"
    assert doc.text.count("сигнал") == 1


def test_rtf_picture_marker():
    rtf = (
        r"{\rtf1\ansi\ansicpg1251 "
        r"{\pict\pngblip\picwgoal100\pichgoal100 89504e47} "
        r"Text after picture\par}"
    )
    doc = extract_document(rtf.encode("ascii"), "doc.rtf")
    assert "[изображение]" in doc.text.splitlines()
    assert "Text after picture" in doc.text
    assert "89504e47" not in doc.text  # hex-данные картинки не текст


def test_search_book_page_single_pass_total_spans_and_lines():
    # rc1-fix-3 (P0-6): одна страница одним проходом — окно, точный итог
    # и разрешённые спаны; повторная страница с кэша спаны не пересчитывает.
    from book_analyzer.core import chapter_spans, search_book_page

    text = "Глава 1\nальфа\nбета альфа\nГлава 2\nальфа альфа\nхвост"
    chapters = [
        Chapter("Глава 1", "альфа\nбета альфа"),
        Chapter("Глава 2", "альфа альфа\nхвост"),
    ]
    page = search_book_page(text, chapters, "альфа", limit=2)
    assert page.total == 4
    assert [h.offset for h in page.hits] == [8, 19]
    assert [h.line_no for h in page.hits] == [2, 3]
    assert [h.chapter_index for h in page.hits] == [0, 0]
    expected_spans = tuple(chapter_spans(text, chapters))
    assert page.spans == expected_spans

    # Вторая страница: спаны переданы из первой — результат тот же, а
    # подстрочный пересчёт не нужен (spans приняты как есть).
    page2 = search_book_page(
        text, chapters, "альфа", limit=2, offset=2, spans=page.spans
    )
    assert page2.total == 4
    assert [h.line_no for h in page2.hits] == [5, 5]
    assert [h.chapter_index for h in page2.hits] == [1, 1]
    assert page2.spans == page.spans

    # Совпадение на границе offset=0 и пустой запрос.
    first = search_book_page(text, chapters, "альфа", limit=1)
    assert first.hits[0].line_no == 2
    with pytest.raises(ValueError):
        search_book_page(text, chapters, "  ")
