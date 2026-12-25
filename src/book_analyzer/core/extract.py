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
from dataclasses import dataclass
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

from .epub import EpubError, epub_to_text, parse_epub
from .fb2 import Fb2Error, fb2_to_text, is_fb2_bytes, parse_fb2
from .models import Chapter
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


def classify_text_name(name: str) -> str | None:
    """Формат по имени файла (``.fb2.zip`` — составной суффикс), иначе None."""
    lowered = name.casefold()
    if lowered.endswith(_COMPOUND_SUFFIX):
        return "fb2"
    return _SUFFIX_FORMATS.get(Path(lowered).suffix)


def is_supported_text_name(name: str) -> bool:
    return classify_text_name(name) is not None


def iter_searchable_files(folder: str | Path, *, recursive: bool = True) -> list[Path]:
    """Все поддерживаемые поиском файлы папки (по возрастанию пути).

    В отличие от ``library.iter_book_files`` включает не только книги,
    но и .md/.html/.docx/.odt/.rtf: поиск по папке — по всем текстам.
    """
    root = Path(folder)
    if not root.is_dir():
        return []
    candidates = root.rglob("*") if recursive else root.glob("*")
    return sorted(
        (p for p in candidates if p.is_file() and is_supported_text_name(p.name)),
        key=lambda p: str(p).casefold(),
    )


# ---------------------------------------------------------------------------
# HTML (.html/.htm/.xhtml) — только теги, текст по блокам построчно
# ---------------------------------------------------------------------------

_HTML_BLOCKS = {
    "address", "article", "aside", "blockquote", "dd", "div", "dl", "dt",
    "figcaption", "figure", "footer", "header", "li", "main", "nav", "ol",
    "p", "section", "table", "td", "th", "tr", "ul",
    "h1", "h2", "h3", "h4", "h5", "h6",
}
_HTML_SKIP = {"script", "style", "head"}


class _HTMLTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _HTML_SKIP:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in _HTML_BLOCKS or tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _HTML_SKIP:
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag in _HTML_BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)


def html_to_text(html_text: str) -> str:
    """Текст HTML построчно; script/style/``<head>`` пропускаются."""
    parser = _HTMLTextParser()
    parser.feed(html_text)
    parser.close()
    lines = [
        re.sub(r"\s+", " ", line).strip() for line in "".join(parser.parts).splitlines()
    ]
    return "\n".join(line for line in lines if line)


def _looks_like_html(text: str) -> bool:
    head = text.lstrip()[:512].casefold()
    return ("<html" in head or "<!doctype html" in head or "<body" in head)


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
    except zipfile.BadZipFile as exc:
        raise ExtractError(f"{what}: не ZIP-архив") from exc


def _zip_member_names(data: bytes) -> set[str]:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            return {name.casefold() for name in archive.namelist()}
    except zipfile.BadZipFile:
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


def _docx_to_text(data: bytes) -> str:
    with _zip_archive(data, "DOCX") as archive:
        _check_unpacked_size(archive)
        names = {name.casefold(): name for name in archive.namelist()}
        member = names.get("word/document.xml")
        if member is None:
            raise ExtractError("DOCX: нет word/document.xml")
        raw = archive.read(member)
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise ExtractError(f"DOCX: битый document.xml: {exc}") from exc
    skip = {"instrtext", "del", "object"}
    paragraphs = [
        _paragraph_text(elem, skip)
        for elem in root.iter()
        if _localname(elem.tag) == "p"
    ]
    return "\n".join(p for p in paragraphs if p)


def _odt_to_text(data: bytes) -> str:
    with _zip_archive(data, "ODT") as archive:
        _check_unpacked_size(archive)
        names = {name.casefold(): name for name in archive.namelist()}
        member = names.get("content.xml")
        if member is None:
            raise ExtractError("ODT: нет content.xml")
        raw = archive.read(member)
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise ExtractError(f"ODT: битый content.xml: {exc}") from exc
    skip = {"note"}
    paragraphs = [
        _paragraph_text(elem, skip)
        for elem in root.iter()
        if _localname(elem.tag) in ("p", "h")
    ]
    return "\n".join(p for p in paragraphs if p)


# ---------------------------------------------------------------------------
# RTF (.rtf) — минимальный парсер: абзацы, табы, \'hh, \uN, пропуск служебного
# ---------------------------------------------------------------------------

_RTF_SKIP_DESTINATIONS = {
    "annotation", "colortbl", "datastore", "fonttbl", "footer", "footerl",
    "footerr", "footnote", "header", "headerl", "headerr", "info", "listoverridetable",
    "listtable", "object", "pict", "rsidtbl", "stylesheet", "themelang", "xmlnstbl",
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
            skip_stack.append(
                skip_stack[-1] or _rtf_group_is_destination(raw, i + 1)
            )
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
                        bytes([int(pair, 16)]).decode(
                            _rtf_codec(codepage), errors="replace"
                        )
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
    return ExtractedDocument(
        text=epub_to_text(book),
        format="epub",
        chapters=book.chapters,
        title=book.title,
        author=book.author,
    )


def _fb2_document(data: bytes) -> ExtractedDocument:
    try:
        book = parse_fb2(data)
    except Fb2Error as exc:
        raise ExtractError(str(exc)) from exc
    return ExtractedDocument(
        text=fb2_to_text(book),
        format="fb2",
        chapters=book.chapters,
        title=book.title,
        author=book.author,
    )


_MD_HEADING = re.compile(r"^#{1,2}\s+(.*\S)\s*$")


def _markdown_chapters(text: str) -> tuple[Chapter, ...] | None:
    """Главы Markdown по заголовкам ``#``/``##``; без заголовков — None.

    Текст до первого заголовка становится вводной главой «Вступление»,
    чтобы совпадения в преамбуле тоже имели главу.
    """
    chapters: list[Chapter] = []
    title: str | None = None
    buffer: list[str] = []
    seen_heading = False

    def flush() -> None:
        nonlocal title, buffer
        if title is not None:
            chapters.append(Chapter(title, "\n".join(buffer)))
        title, buffer = None, []

    for line in text.splitlines():
        match = _MD_HEADING.match(line)
        if match:
            if not seen_heading and any(part.strip() for part in buffer):
                chapters.append(Chapter("Вступление", "\n".join(buffer)))
                buffer = []
            else:
                flush()
            seen_heading = True
            title = match.group(1).strip().rstrip("#").strip()
        else:
            buffer.append(line)
    if seen_heading:
        flush()
    return tuple(chapters) if seen_heading and chapters else None


def extract_document(data: bytes, name: str = "") -> ExtractedDocument:
    """Текст из байтов файла; формат — по содержимому, затем по имени.

    Порядок важен: ZIP-форматы (FB2.ZIP/DOCX/ODT/EPUB) различаются по
    членам архива, поскольку все начинаются с PK; неверно названный
    файл всё равно распознаётся. Дальше — сниффы RTF/HTML, остальное —
    текстовое декодирование с автоопределением кодировки (как книги).
    """
    fmt = classify_text_name(name)
    if fmt == "fb2" or is_fb2_bytes(data):
        return _fb2_document(data)
    if fmt == "docx":
        return ExtractedDocument(text=_docx_to_text(data), format="docx")
    if fmt == "odt":
        return ExtractedDocument(text=_odt_to_text(data), format="odt")
    if fmt == "epub":
        return _epub_document(data)
    if data[:2] == b"PK":  # неверно названный ZIP-документ
        members = _zip_member_names(data)
        if "word/document.xml" in members:
            return ExtractedDocument(text=_docx_to_text(data), format="docx")
        if "content.xml" in members and "meta-inf/container.xml" not in members:
            return ExtractedDocument(text=_odt_to_text(data), format="odt")
        return _epub_document(data)
    if fmt == "rtf" or data.lstrip()[:6] == b"{\\rtf":
        return ExtractedDocument(text=rtf_to_text(data), format="rtf")
    if fmt == "html":
        return ExtractedDocument(
            text=html_to_text(_decode_markup_bytes(data)), format="html"
        )
    if fmt == "md":
        text = _reject_binary(_decode_markup_bytes(data))
        return ExtractedDocument(
            text=text, format="md", chapters=_markdown_chapters(text)
        )
    text = decode_book_bytes(data)
    _reject_binary(text)
    if fmt is None and _looks_like_html(text):
        return ExtractedDocument(text=html_to_text(text), format="html")
    return ExtractedDocument(text=text, format=fmt or "txt")


def extract_document_from_path(path: str | Path) -> ExtractedDocument:
    """``extract_document`` одним чтением файла с диска."""
    file_path = Path(path)
    return extract_document(file_path.read_bytes(), file_path.name)
