# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Извлечение текста из файлов разных текстовых форматов.

Нужно поиску по папке (волна C): книга это или нет — для поиска важен
только текст. Поддерживаются .txt (кодировка автоопределяется, как у
книг), .epub и .fb2 (через их парсеры, с главами), .md, .html/.htm,
.docx, .odt и .rtf (простые экстракторы только на stdlib). Формат
ZIP-архивов определяется по содержимому (членам архива), а не по
расширению: DOCX/ODT/EPUB/FB2.ZIP — все PK, и неверно названный файл
не должен ломать поиск.

Чистое ядро без Qt; ``chapters`` заполнены только у EPUB/FB2.
"""

from __future__ import annotations

import codecs
import re
import zipfile
import zlib
from dataclasses import dataclass
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

from .epub import EpubError, parse_epub
from .fb2 import Fb2Error, is_fb2_bytes, parse_fb2
from .models import Chapter, join_chapters_with_spans
from .text_io import decode_book_bytes

__all__ = [
    "MAX_EXTRACT_UNPACKED_SIZE",
    "TEXT_SUFFIXES",
    "ExtractError",
    "ExtractedDocument",
    "classify_text_name",
    "extract_document",
    "extract_document_from_path",
    "html_to_text",
    "is_supported_text_name",
    "iter_searchable_files",
    "rtf_to_text",
]

# Суммарный распакованный размер DOCX/ODT; защита от zip-бомб (как у EPUB).
MAX_EXTRACT_UNPACKED_SIZE = 256 * 1024 * 1024

_SUFFIX_FORMATS = {
    ".txt": "txt",
    ".md": "md",
    ".markdown": "md",
    ".html": "html",
    ".htm": "html",
    ".xhtml": "html",
    ".docx": "docx",
    ".odt": "odt",
    ".rtf": "rtf",
    ".epub": "epub",
    ".fb2": "fb2",
}
TEXT_SUFFIXES = frozenset(_SUFFIX_FORMATS)
_COMPOUND_SUFFIX = ".fb2.zip"


class ExtractError(ValueError):
    """Файл не является читаемым текстовым документом."""


@dataclass(frozen=True)
class ExtractedDocument:
    """Текст одного файла; у EPUB/FB2 дополнительно главы и метаданные."""

    text: str
    format: str  # "txt" | "epub" | "fb2" | "md" | "html" | "docx" | "odt" | "rtf"
    chapters: tuple[Chapter, ...] | None = None
    title: str = ""
    author: str = ""
    # Спаны тел глав в ``text``, построенные при извлечении (#21) — поиск
    # по папке не ищет подстроку тела в склеенном тексте задним числом.
    chapter_spans: tuple[tuple[int, int], ...] | None = None


def classify_text_name(name: str) -> str | None:
    """Формат по имени файла (``.fb2.zip`` — составной суффикс), иначе None."""
    lowered = name.casefold()
    if lowered.endswith(_COMPOUND_SUFFIX):
        return "fb2"
    return _SUFFIX_FORMATS.get(Path(lowered).suffix)


def is_supported_text_name(name: str) -> bool:
    return classify_text_name(name) is not None


def iter_searchable_files(
    folder: str | Path, *, recursive: bool = True, max_depth: int = 32
) -> list[Path]:
    """Все поддерживаемые поиском файлы папки (по возрастанию пути).

    В отличие от ``library.iter_book_files`` включает не только книги,
    но и .md/.html/.docx/.odt/.rtf: поиск по папке — по всем текстам.

    Обход защищён от ловушек файловой системы (#23): скрытые папки
    (имя с точки) пропускаются, глубина ограничена ``max_depth``,
    уже посещённые каталоги (по разрешённому пути) повторно не
    обходятся — циклы симлинков не зацикливают поиск.
    """
    root = Path(folder)
    if not root.is_dir():
        return []
    found: list[Path] = []
    try:
        visited = {root.resolve()}
    except OSError:
        visited = set()
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                if not recursive or entry.name.startswith("."):
                    continue
                if depth + 1 > max_depth:
                    continue
                try:
                    resolved = entry.resolve()
                except OSError:
                    continue
                if resolved in visited:
                    continue
                visited.add(resolved)
                stack.append((entry, depth + 1))
            elif entry.is_file() and is_supported_text_name(entry.name):
                found.append(entry)
    return sorted(found, key=lambda p: str(p).casefold())


# ---------------------------------------------------------------------------
# HTML (.html/.htm/.xhtml) — только теги, текст по блокам построчно
# ---------------------------------------------------------------------------

_HTML_BLOCKS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "dd",
    "div",
    "dl",
    "dt",
    "figcaption",
    "figure",
    "footer",
    "header",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "section",
    "table",
    "td",
    "th",
    "tr",
    "ul",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
}
_HTML_SKIP = {"script", "style", "head"}


class _HTMLTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "title":
            self._in_title = True
        if tag in _HTML_SKIP:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in _HTML_BLOCKS or tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in _HTML_SKIP:
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag in _HTML_BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if not self._skip_depth:
            self.parts.append(data)


def html_to_text(html_text: str) -> str:
    """Текст HTML построчно; script/style/``<head>`` пропускаются."""
    return _html_text_and_title(html_text)[0]


def _html_text_and_title(html_text: str) -> tuple[str, str]:
    """(текст, title из ``<head>``) — заголовок страницы идёт в метаданные (#21)."""
    parser = _HTMLTextParser()
    parser.feed(html_text)
    parser.close()
    lines = [re.sub(r"\s+", " ", line).strip() for line in "".join(parser.parts).splitlines()]
    title = " ".join("".join(parser.title_parts).split())
    return "\n".join(line for line in lines if line), title


def _looks_like_html(text: str) -> bool:
    head = text.lstrip()[:512].casefold()
    return "<html" in head or "<!doctype html" in head or "<body" in head


def _decode_markup_bytes(data: bytes) -> str:
    """Декодировать разметку (HTML/MD): строгий UTF-8 раньше прозового детектора.

    Детектор ``decode_book_bytes`` обучен на образцах русской прозы и на
    короткой разметке может выбрать CP1251 для валидного UTF-8 (кракозябры
    тоже «кириллические» и набирают очки). UTF-16 сюда не попадает:
    после строгого UTF-8 NUL-символы означают именно её — тогда детектор.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return decode_book_bytes(data)
    if "\x00" in text[:1024]:
        return decode_book_bytes(data)
    return text


# ---------------------------------------------------------------------------
# OOXML / ODF (.docx, .odt) — абзацы из XML внутри ZIP
# ---------------------------------------------------------------------------


def _localname(tag: object) -> str:
    return tag.rsplit("}", 1)[-1].casefold() if isinstance(tag, str) else ""


def _check_unpacked_size(archive: zipfile.ZipFile) -> None:
    total = sum(info.file_size for info in archive.infolist())
    if total > MAX_EXTRACT_UNPACKED_SIZE:
        raise ExtractError("распакованный размер архива больше 256 МБ")


def _zip_archive(data: bytes, what: str) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(BytesIO(data))
    except (zipfile.BadZipFile, UnicodeDecodeError) as exc:
        raise ExtractError(f"{what}: не ZIP-архив") from exc


def _zip_member_names(data: bytes) -> set[str]:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            return {name.casefold() for name in archive.namelist()}
    except (zipfile.BadZipFile, UnicodeDecodeError):
        return set()


def _walk_word_text(elem: ElementTree.Element, parts: list[str], skip: set[str]) -> None:
    """Собрать текст элемента: ``t``-узлы как есть, tab/br — управляющими."""
    name = _localname(elem.tag)
    if name in skip:
        return
    if name == "tab":
        parts.append("\t")
        return
    if name in ("br", "cr", "line-break"):
        parts.append("\n")
        return
    if name in ("drawing", "pict", "frame", "image"):
        # Картинка: явный маркер, как в EPUB/FB2, — без молчаливых дыр (#23).
        parts.append(" [изображение] ")
        return
    if name == "s":  # ODF: сжат пробельный повтор
        parts.append(" ")
        return
    if elem.text:
        parts.append(elem.text)
    for child in elem:
        _walk_word_text(child, parts, skip)
        if child.tail:
            parts.append(child.tail)


def _paragraph_text(elem: ElementTree.Element, skip: set[str]) -> str:
    parts: list[str] = []
    _walk_word_text(elem, parts, skip)
    return "".join(parts).strip()


def _word_part_paragraphs(raw: bytes, skip: set[str]) -> list[str]:
    """Абзацы одной word/-части; битый XML даёт пустой список, а не ошибку."""
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        return []
    return [
        text
        for elem in root.iter()
        if _localname(elem.tag) == "p"
        for text in [_paragraph_text(elem, skip)]
        if text
    ]


def _docx_body_lines(elem: ElementTree.Element, skip: set[str], out: list[str]) -> None:
    """Строки тела DOCX в порядке документа: абзацы и строки таблиц (#23).

    Таблица (``w:tbl``) сворачивается в строки «ячейка | ячейка» — как во
    FB2; абзацы внутри ячеек друг от друга не отделяются построчно.
    """
    name = _localname(elem.tag)
    if name == "tbl":
        for row in elem.iter():
            if _localname(row.tag) != "tr":
                continue
            cells: list[str] = []
            for cell in row:
                if _localname(cell.tag) != "tc":
                    continue
                texts = [
                    text
                    for paragraph in cell.iter()
                    if _localname(paragraph.tag) == "p"
                    for text in [_paragraph_text(paragraph, skip)]
                    if text
                ]
                cells.append(" ".join(texts))
            if any(cells):
                out.append(" | ".join(cells))
        return
    if name == "p":
        text = _paragraph_text(elem, skip)
        if text:
            out.append(text)
        return
    for child in elem:
        _docx_body_lines(child, skip, out)


def _docx_to_text(data: bytes) -> str:
    """Текст DOCX: тело, затем колонтитулы, сноски и концевые сноски.

    Заголовки/нижние колонтитулы (word/header*.xml, word/footer*.xml) и
    сноски (word/footnotes.xml, endnotes.xml) — отдельные части пакета;
    их абзацы добавляются после тела отдельными строками (#21), чтобы
    поисковый текст был полным. Текстовые поля: код поля (instrText)
    по-прежнему пропускается, виден результат поля в теле.
    """
    skip = {"instrtext", "del", "object"}
    with _zip_archive(data, "DOCX") as archive:
        _check_unpacked_size(archive)
        names = {name.casefold(): name for name in archive.namelist()}
        member = names.get("word/document.xml")
        if member is None:
            raise ExtractError("DOCX: нет word/document.xml")
        try:
            raw = archive.read(member)
        except (
            KeyError,
            OSError,
            RuntimeError,
            EOFError,
            zipfile.BadZipFile,
            NotImplementedError,
            zlib.error,
        ) as exc:
            raise ExtractError(f"DOCX: не читается word/document.xml: {exc}") from exc
        extra_parts = [
            names[key]
            for key in sorted(names)
            if re.fullmatch(r"word/(header|footer)\d*\.xml", key)
        ] + [names[key] for key in ("word/footnotes.xml", "word/endnotes.xml") if key in names]
        extra_raws = []
        for part in extra_parts:
            try:
                extra_raws.append(archive.read(part))
            except (
                KeyError,
                OSError,
                RuntimeError,
                EOFError,
                zipfile.BadZipFile,
                NotImplementedError,
                zlib.error,
            ):
                continue
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise ExtractError(f"DOCX: битый document.xml: {exc}") from exc
    paragraphs: list[str] = []
    try:
        _docx_body_lines(root, skip, paragraphs)
        for extra in extra_raws:
            paragraphs.extend(_word_part_paragraphs(extra, skip))
    except RecursionError as exc:
        raise ExtractError("DOCX: слишком глубокая вложенность документа") from exc
    return "\n".join(paragraphs)


def _odt_table_rows(table: ElementTree.Element, skip: set[str]) -> list[str]:
    """Строки таблицы ODT: «ячейка | ячейка» (вложенные таблицы пропускаем)."""
    rows: list[str] = []

    def walk(elem: ElementTree.Element) -> None:
        for child in elem:
            name = _localname(child.tag)
            if name == "table":
                continue  # вложенная таблица не разворачивается дважды
            if name == "table-row":
                cells: list[str] = []
                for cell in child:
                    if _localname(cell.tag) != "table-cell":
                        continue
                    texts = [
                        text
                        for paragraph in cell.iter()
                        if _localname(paragraph.tag) in ("p", "h")
                        for text in [_paragraph_text(paragraph, skip)]
                        if text
                    ]
                    cells.append(" ".join(texts))
                if any(cells):
                    rows.append(" | ".join(cells))
                continue
            walk(child)

    walk(table)
    return rows


def _odt_body_lines(
    elem: ElementTree.Element,
    skip: set[str],
    inside_notes: set[int],
    out: list[str],
) -> None:
    """Строки тела ODT в порядке документа: абзацы/заголовки и таблицы (#23)."""
    name = _localname(elem.tag)
    if name == "table":
        out.extend(_odt_table_rows(elem, skip))
        return
    if name in ("p", "h") and id(elem) not in inside_notes:
        text = _paragraph_text(elem, skip)
        if text:
            out.append(text)
        return
    for child in elem:
        _odt_body_lines(child, skip, inside_notes, out)


def _odt_to_text(data: bytes) -> str:
    with _zip_archive(data, "ODT") as archive:
        _check_unpacked_size(archive)
        names = {name.casefold(): name for name in archive.namelist()}
        member = names.get("content.xml")
        if member is None:
            raise ExtractError("ODT: нет content.xml")
        try:
            raw = archive.read(member)
        except (
            KeyError,
            OSError,
            RuntimeError,
            EOFError,
            zipfile.BadZipFile,
            NotImplementedError,
            zlib.error,
        ) as exc:
            raise ExtractError(f"ODT: не читается content.xml: {exc}") from exc
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise ExtractError(f"ODT: битый content.xml: {exc}") from exc
    skip = {"note"}
    notes = [elem for elem in root.iter() if _localname(elem.tag) == "note"]
    # Элементы внутри сносок основным проходом не собираем (придут строками ниже).
    inside_notes = {id(elem) for note in notes for elem in note.iter()}
    paragraphs: list[str] = []
    try:
        _odt_body_lines(root, skip, inside_notes, paragraphs)
        # Сноски: тела note (без note-citation) — отдельными строками в конце (#21).
        for note in notes:
            note_texts = [
                _paragraph_text(elem, set())
                for elem in note.iter()
                if _localname(elem.tag) in ("p", "h")
            ]
            joined = " ".join(text for text in note_texts if text)
            if joined:
                paragraphs.append(joined)
    except RecursionError as exc:
        raise ExtractError("ODT: слишком глубокая вложенность документа") from exc
    return "\n".join(paragraphs)


# ---------------------------------------------------------------------------
# RTF (.rtf) — минимальный парсер: абзацы, табы, \'hh, \uN, пропуск служебного
# ---------------------------------------------------------------------------

_RTF_SKIP_DESTINATIONS = {
    "annotation",
    "colortbl",
    "datastore",
    "fonttbl",
    "footer",
    "footerl",
    "footerr",
    "footnote",
    "header",
    "headerl",
    "headerr",
    "info",
    "listoverridetable",
    "listtable",
    "object",
    "pict",
    "rsidtbl",
    "stylesheet",
    "themelang",
    "xmlnstbl",
}
_RTF_HEX = set("0123456789abcdefABCDEF")


def _rtf_codec(codepage: int | None) -> str:
    if codepage == 65001:
        return "utf-8"
    name = f"cp{codepage}" if codepage else "cp1252"
    try:
        codecs.lookup(name)
    except LookupError:
        return "cp1252"
    return name


def _rtf_group_is_picture(raw: str, pos: int) -> bool:
    """Группа-картинка: ``{\\pict ...}`` или ``{\\*\\shppict ...}``."""
    return bool(re.match(r"\\(\*\\shppict\b|pict\b)", raw[pos : pos + 24]))


def _rtf_group_is_destination(raw: str, pos: int) -> bool:
    """Группа ``{...}`` служебная, если начинается с ``\\*`` или известного назначения."""
    if raw[pos : pos + 2] == "\\*":
        return True
    match = re.match(r"\\([A-Za-z]+)", raw[pos : pos + 32])
    return bool(match and match.group(1).casefold() in _RTF_SKIP_DESTINATIONS)


def rtf_to_text(data: bytes) -> str:
    """Текст RTF построчно (``\\par`` — новая строка); служебные группы пропускаются."""
    raw = data.decode("cp1252", errors="replace")
    out: list[str] = []
    skip_stack: list[bool] = [False]
    uc_stack: list[int] = [1]
    codepage: int | None = None
    i, n = 0, len(raw)
    while i < n:
        ch = raw[i]
        if ch == "{":
            if not skip_stack[-1] and _rtf_group_is_picture(raw, i + 1):
                # Картинка не читается текстом — явный маркер вместо дыры (#23);
                # содержимое группы по-прежнему служебное и пропускается.
                out.append("\n[изображение]\n")
            skip_stack.append(skip_stack[-1] or _rtf_group_is_destination(raw, i + 1))
            uc_stack.append(uc_stack[-1])
            i += 1
            continue
        if ch == "}":
            if len(skip_stack) > 1:
                skip_stack.pop()
                uc_stack.pop()
            i += 1
            continue
        if ch == "\\":
            if i + 1 >= n:
                break
            nxt = raw[i + 1]
            if nxt == "'":  # \'hh — байт в кодовой странице документа
                pair = raw[i + 2 : i + 4]
                if (
                    len(pair) == 2
                    and pair[0] in _RTF_HEX
                    and pair[1] in _RTF_HEX
                    and not skip_stack[-1]
                ):
                    out.append(
                        bytes([int(pair, 16)]).decode(_rtf_codec(codepage), errors="replace")
                    )
                i += 4
                continue
            if nxt.isalpha():  # управляющее слово с необязательным параметром
                j = i + 1
                while j < n and raw[j].isalpha():
                    j += 1
                word = raw[i + 1 : j].casefold()
                k = j
                if k < n and raw[k] in "+-":
                    k += 1
                digits_start = k
                while k < n and raw[k].isdigit():
                    k += 1
                param: int | None = None
                if k > digits_start:
                    try:
                        param = int(raw[j:k])
                    except ValueError:
                        param = None
                if k < n and raw[k] == " ":
                    k += 1  # один пробел — разделитель слова, не текст
                if not skip_stack[-1]:
                    if word == "ansicpg" and param is not None:
                        codepage = param
                    elif word in ("par", "line", "row"):
                        out.append("\n")
                    elif word in ("tab", "cell"):
                        out.append("\t")
                    elif word == "uc" and param is not None:
                        uc_stack[-1] = param
                    elif word == "u" and param is not None:
                        codepoint = param + 65536 if param < 0 else param
                        try:
                            out.append(chr(codepoint))
                        except ValueError:
                            pass
                        # Пропустить uc запасных символов (\'hh считается одним)
                        remaining = uc_stack[-1]
                        while remaining > 0 and k < n:
                            if raw[k] == "\\" and k + 1 < n and raw[k + 1] == "'":
                                k += 4
                            else:
                                k += 1
                            remaining -= 1
                    elif word == "bin" and param is not None:
                        k += param  # бинарные данные после слова пропускаем
                i = k
                continue
            # Управляющий символ
            if not skip_stack[-1]:
                if nxt in "{}\\":
                    out.append(nxt)
                elif nxt == "~":
                    out.append("\u00a0")
                elif nxt == "-":
                    out.append("\u00ad")
                elif nxt == "_":
                    out.append("\u2011")
                elif nxt in "\r\n":
                    out.append("\n")
            i += 2
            continue
        if ch not in "\r\n" and not skip_stack[-1]:
            out.append(ch)
        i += 1
    lines = [re.sub(r" {2,}", " ", line).strip() for line in "".join(out).splitlines()]
    return "\n".join(line for line in lines if line)


# ---------------------------------------------------------------------------
# Диспетч по содержимому и имени
# ---------------------------------------------------------------------------


def _reject_binary(text: str) -> str:
    if "\x00" in text:
        raise ExtractError("похоже на бинарный файл, а не на текст")
    return text


def _epub_document(data: bytes) -> ExtractedDocument:
    try:
        book = parse_epub(data)
    except EpubError as exc:
        raise ExtractError(str(exc)) from exc
    text, spans = join_chapters_with_spans(book.chapters)
    return ExtractedDocument(
        text=text,
        format="epub",
        chapters=book.chapters,
        title=book.title,
        author=book.author,
        chapter_spans=spans,
    )


def _fb2_document(data: bytes) -> ExtractedDocument:
    try:
        book = parse_fb2(data)
    except Fb2Error as exc:
        raise ExtractError(str(exc)) from exc
    text, spans = join_chapters_with_spans(book.chapters)
    return ExtractedDocument(
        text=text,
        format="fb2",
        chapters=book.chapters,
        title=book.title,
        author=book.author,
        chapter_spans=spans,
    )


_MD_HEADING = re.compile(r"^#{1,3}\s+(.*\S)\s*$")


def _markdown_chapters_and_spans(
    text: str,
) -> tuple[tuple[Chapter, ...] | None, tuple[tuple[int, int], ...] | None]:
    """Главы Markdown по заголовкам ``#``—``###`` и спаны их тел в исходном тексте.

    Текст до первого заголовка становится вводной главой «Вступление»,
    чтобы совпадения в преамбуле тоже имели главу. Спан главы — от первой
    строки её тела до конца последней (без завершающего перевода строки),
    в исходных смещениях текста документа.
    """
    chapters: list[Chapter] = []
    spans: list[tuple[int, int]] = []
    current_title: str | None = None
    buffer: list[str] = []
    content_start: int | None = None
    content_end = 0
    offset = 0
    seen_heading = False

    def finish() -> None:
        nonlocal current_title, buffer, content_start, content_end
        if current_title is not None:
            chapters.append(Chapter(current_title, "\n".join(buffer)))
            spans.append((content_start or content_end, content_end))
        current_title, buffer, content_start, content_end = None, [], None, 0

    for raw_line in text.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        line_start = offset
        offset += len(raw_line)
        match = _MD_HEADING.match(line)
        if match:
            if not seen_heading and any(part.strip() for part in buffer):
                chapters.append(Chapter("Вступление", "\n".join(buffer)))
                spans.append((0, content_end))
            else:
                finish()
            seen_heading = True
            current_title = match.group(1).strip().rstrip("#").strip()
            buffer, content_start, content_end = [], None, line_start
        else:
            if current_title is not None or not seen_heading:
                if content_start is None:
                    content_start = line_start
                content_end = line_start + len(line)
            buffer.append(line)
    if seen_heading:
        finish()
    if seen_heading and chapters:
        return tuple(chapters), tuple(spans)
    return None, None


def _markdown_chapters(text: str) -> tuple[Chapter, ...] | None:
    return _markdown_chapters_and_spans(text)[0]


def _zip_mimetype(data: bytes) -> str:
    """Содержимое служебного mimetype-члена ZIP (EPUB), пусто при отсутствии."""
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            for info in archive.infolist():
                if info.filename.casefold() == "mimetype":
                    return archive.read(info.filename).decode("ascii", "ignore").strip()
    except (
        zipfile.BadZipFile,
        KeyError,
        OSError,
        RuntimeError,
        EOFError,
        UnicodeDecodeError,
        NotImplementedError,
        zlib.error,
    ):
        return ""
    return ""


def _extract_zip_by_members(data: bytes, fmt: str | None) -> ExtractedDocument:
    """Диспетч ZIP по членам архива, а не по расширению имени (#21).

    Приоритет содержимого: .fb2 внутри → word/document.xml (DOCX) →
    mimetype application/epub+zip или META-INF/container.xml (EPUB) →
    content.xml (ODT). Неопознанный ZIP пробует парсер по имени файла,
    иначе — EPUB-диагностику, как раньше.
    """
    members = _zip_member_names(data)
    if any(name.endswith(".fb2") for name in members):
        return _fb2_document(data)
    if "word/document.xml" in members:
        return ExtractedDocument(text=_docx_to_text(data), format="docx")
    if _zip_mimetype(data).casefold().startswith("application/epub+zip") or (
        "meta-inf/container.xml" in members
    ):
        return _epub_document(data)
    if "content.xml" in members:
        return ExtractedDocument(text=_odt_to_text(data), format="odt")
    if fmt == "docx":
        return ExtractedDocument(text=_docx_to_text(data), format="docx")
    if fmt == "odt":
        return ExtractedDocument(text=_odt_to_text(data), format="odt")
    if fmt == "fb2":
        return _fb2_document(data)
    return _epub_document(data)


def _extract_document(data: bytes, name: str = "") -> ExtractedDocument:
    """Текст из байтов файла; формат — по содержимому, затем по имени.

    Порядок важен: ZIP-форматы (FB2.ZIP/DOCX/ODT/EPUB) различаются по
    членам архива, поскольку все начинаются с PK; неверно названный
    файл всё равно распознаётся. Дальше — сниффы RTF/HTML, остальное —
    текстовое декодирование с автоопределением кодировки (как книги).
    """
    fmt = classify_text_name(name)
    if data[:2] == b"PK":  # все ZIP-форматы различаются по членам архива
        return _extract_zip_by_members(data, fmt)
    if fmt == "fb2" or is_fb2_bytes(data):
        return _fb2_document(data)
    if fmt == "docx":
        return ExtractedDocument(text=_docx_to_text(data), format="docx")
    if fmt == "odt":
        return ExtractedDocument(text=_odt_to_text(data), format="odt")
    if fmt == "epub":
        return _epub_document(data)
    if fmt == "rtf" or data.lstrip()[:6] == b"{\\rtf":
        return ExtractedDocument(text=rtf_to_text(data), format="rtf")
    if fmt == "html":
        html_text, html_title = _html_text_and_title(_decode_markup_bytes(data))
        return ExtractedDocument(text=html_text, format="html", title=html_title)
    if fmt == "md":
        text = _reject_binary(_decode_markup_bytes(data))
        md_chapters, md_spans = _markdown_chapters_and_spans(text)
        return ExtractedDocument(
            text=text, format="md", chapters=md_chapters, chapter_spans=md_spans
        )
    text = decode_book_bytes(data)
    _reject_binary(text)
    if fmt is None and _looks_like_html(text):
        html_text, html_title = _html_text_and_title(text)
        return ExtractedDocument(text=html_text, format="html", title=html_title)
    return ExtractedDocument(text=text, format=fmt or "txt")


def extract_document(data: bytes, name: str = "") -> ExtractedDocument:
    """Публичный вход извлечения: контракт — только ``ExtractError``.

    Точечные обработчики в парсерах дают предметные сообщения; здесь —
    страховочная сетка от механических ошибок низшего уровня (битый
    центральный каталог ZIP, неподдерживаемое сжатие, zlib, рекурсия
    на патологически глубоком документе), чтобы интерфейс никогда не
    падал необработанным исключением парсера.
    """
    try:
        return _extract_document(data, name)
    except ExtractError:
        raise
    except (
        EOFError,
        NotImplementedError,
        RecursionError,
        UnicodeDecodeError,
        zipfile.BadZipFile,
        zlib.error,
    ) as exc:
        fmt = classify_text_name(name)
        what = fmt or "файл"
        raise ExtractError(f"{what}: повреждённые данные: {exc}") from exc


def extract_document_from_path(path: str | Path) -> ExtractedDocument:
    """``extract_document`` одним чтением файла с диска."""
    file_path = Path(path)
    return extract_document(file_path.read_bytes(), file_path.name)
