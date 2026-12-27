# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Чтение EPUB (ZIP + XML) только стандартными средствами Python.

EPUB — это ZIP-архив: ``META-INF/container.xml`` указывает OPF-пакет,
в нём манифест связывает id с файлами, а spine задаёт порядок чтения.
Чистое ядро без Qt: результатом являются обычные ``Chapter`` модели,
поэтому читалка/аналитика/аннотации работают с EPUB-книгой точно так
же, как с .txt. Новых зависимостей не добавляется (exe не тяжелеет).
"""

from __future__ import annotations

import html
import posixpath
import re
import zipfile
import zlib
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import unquote
from xml.etree import ElementTree

from .models import Chapter, join_chapters_with_spans

# Суммарный распакованный размер разумной книги; защита от zip-бомб.
MAX_EPUB_UNPACKED_SIZE = 256 * 1024 * 1024
# Обложка крупнее — не картинка книги, а что-то постороннее; не тащим в библиотеку.
MAX_COVER_SIZE = 10 * 1024 * 1024
_TEXT_MEDIA_TYPES = {
    "application/xhtml+xml",
    "text/html",
    "application/xml",
    "text/xml",
}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCKS = {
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
    *_HEADINGS,
}
_SKIP = {"script", "style", "head"}


class EpubError(ValueError):
    """Файл не является читаемым EPUB (не ZIP, нет OPF, пустой spine…)."""


@dataclass(frozen=True)
class EpubBook:
    """Распарсенная EPUB-книга: метаданные OPF + главы по spine."""

    title: str
    author: str
    chapters: tuple[Chapter, ...]


def is_epub_bytes(data: bytes) -> bool:
    """Сигнатура ZIP-архива; текстовые .txt под неё не попадают."""
    return data[:2] == b"PK"


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


class _TextExtractor:
    """Обход XHTML-дерева в плоские строки: блоки и заголовки — строки."""

    def __init__(self) -> None:
        self._lines: list[str] = []
        self._buffer: list[str] = []
        self.headings: list[str] = []
        self._in_heading = False

    def _flush(self) -> None:
        text = " ".join("".join(self._buffer).split())
        self._buffer.clear()
        if text:
            self._lines.append(text)
            if self._in_heading:
                self.headings.append(text)

    def walk(self, element: ElementTree.Element) -> None:
        name = _local(element.tag)
        if name in _SKIP:
            return
        if name == "br":
            self._flush()
            return
        if name == "img":
            # Картинки текстом не читаются — оставляем явный маркер,
            # чтобы в иллюстрированной книге не было молчаливых дыр.
            alt = " ".join((element.get("alt") or "").split())
            self._buffer.append(f" [изображение: {alt}] " if alt else " [изображение] ")
            return
        is_block = name in _BLOCKS
        if is_block:
            self._flush()
        was_heading = self._in_heading
        if name in _HEADINGS:
            self._in_heading = True
        if element.text:
            self._buffer.append(element.text)
        for child in element:
            self.walk(child)
            if child.tail:
                self._buffer.append(child.tail)
        if is_block:
            self._flush()  # ещё с флагом заголовка — иначе он потеряется
        self._in_heading = was_heading

    def result(self) -> tuple[list[str], list[str]]:
        self._flush()
        return self._lines, self.headings


_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|div|section|article|li|h[1-6]|blockquote|tr|br)\b[^>]*>",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]\s*>", re.IGNORECASE | re.DOTALL)


def _decode_html_bytes(raw: bytes) -> str:
    """UTF-8 (с BOM) → CP1251, как у текстовых книг.

    Локальная копия декодера вместо импорта ``text_io``: тот импортирует
    этот модуль, и цикл на импорте книге не нужен.
    """
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1251")


def _fallback_lines(raw: bytes) -> tuple[list[str], list[str]]:
    """Запасной разбор невалидного XML грубой чисткой тегов (плохой HTML)."""
    text = _decode_html_bytes(raw)
    headings = [
        " ".join(html.unescape(_TAG_RE.sub(" ", match)).split())
        for match in _HEADING_RE.findall(text)
    ]
    text = _SCRIPT_STYLE_RE.sub(" ", text)
    text = _BLOCK_TAG_RE.sub("\n", text)
    text = html.unescape(_TAG_RE.sub(" ", text))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return [line for line in lines if line], [h for h in headings if h]


def _extract_document(raw: bytes) -> tuple[list[str], list[str]]:
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        return _fallback_lines(raw)
    extractor = _TextExtractor()
    try:
        extractor.walk(root)
    except RecursionError:
        return _fallback_lines(raw)
    lines, headings = extractor.result()
    if not lines:  # валидный XML, но текст не извлёкся — попробуем грубо
        return _fallback_lines(raw)
    return lines, headings


def _document_title_tag(raw: bytes) -> str:
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        return ""
    for element in root.iter():
        if _local(element.tag) == "title" and element.text:
            return " ".join(element.text.split())
    return ""


def _find_opf_path(archive: zipfile.ZipFile, names: dict[str, str]) -> str:
    container_name = names.get("META-INF/container.xml")
    if container_name is not None:
        try:
            root = ElementTree.fromstring(archive.read(container_name))
        except (
            ElementTree.ParseError,
            KeyError,
            OSError,
            RuntimeError,
            EOFError,
            UnicodeDecodeError,
            zipfile.BadZipFile,
            NotImplementedError,
            zlib.error,
        ) as exc:
            raise EpubError(f"битый META-INF/container.xml: {exc}") from exc
        for element in root.iter():
            if _local(element.tag) == "rootfile":
                full_path = element.get("full-path")
                if full_path and full_path in names:
                    return names[full_path]
    for normalized, original in names.items():
        if normalized.lower().endswith(".opf"):
            return original
    raise EpubError("EPUB без OPF-пакета (container.xml не указал rootfile)")


def _parse_opf(raw: bytes) -> tuple[dict[str, tuple[str, str]], list[str], str, str]:
    """(манифест id→(href, media-type), spine idref по порядку, title, author)."""
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise EpubError(f"битый OPF-пакет: {exc}") from exc
    manifest: dict[str, tuple[str, str]] = {}
    spine: list[str] = []
    title = ""
    author = ""
    for element in root.iter():
        name = _local(element.tag)
        if name == "item":
            item_id = element.get("id")
            href = element.get("href")
            if item_id and href:
                manifest[item_id] = (href, element.get("media-type", ""))
        elif name == "itemref":
            if element.get("linear", "").lower() != "no":
                idref = element.get("idref")
                if idref:
                    spine.append(idref)
        elif name == "title" and not title and element.text:
            title = " ".join(element.text.split())
        elif name == "creator" and not author and element.text:
            author = " ".join(element.text.split())
    return manifest, spine, title, author


def parse_epub(data: bytes) -> EpubBook:
    """Распарсить байты EPUB в книгу с главами по spine.

    Глава = один текстовый документ spine; заголовок — первый h1–h6
    документа (иначе его ``<title>`` или авто-«Глава N»). Заголовок не
    дублируется первой строкой тела.
    """
    if not is_epub_bytes(data):
        raise EpubError("не EPUB: отсутствует сигнатура ZIP")
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except (zipfile.BadZipFile, UnicodeDecodeError) as exc:
        raise EpubError(f"не EPUB (битый ZIP): {exc}") from exc
    infos = archive.infolist()
    if sum(info.file_size for info in infos) > MAX_EPUB_UNPACKED_SIZE:
        raise EpubError("EPUB слишком большой после распаковки")
    names = {posixpath.normpath(info.filename): info.filename for info in infos}
    if "META-INF/encryption.xml" in names:
        raise EpubError("EPUB защищён DRM (encryption.xml) — такие книги не поддерживаются")

    opf_path = _find_opf_path(archive, names)
    normalized_opf = posixpath.normpath(opf_path)
    opf_dir = posixpath.dirname(normalized_opf)
    try:
        opf_raw = archive.read(opf_path)
    except (
        KeyError,
        OSError,
        RuntimeError,
        EOFError,
        zipfile.BadZipFile,
        NotImplementedError,
        zlib.error,
    ) as exc:
        raise EpubError(f"не читается OPF-пакет: {exc}") from exc
    manifest, spine, title, author = _parse_opf(opf_raw)

    chapters: list[Chapter] = []
    for idref in spine:
        item = manifest.get(idref)
        if item is None:
            continue
        href, media_type = item
        if media_type and media_type.lower() not in _TEXT_MEDIA_TYPES:
            continue
        relative = posixpath.normpath(posixpath.join(opf_dir, unquote(href.split("#", 1)[0])))
        member = names.get(relative)
        if member is None:
            continue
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
        ):
            continue
        lines, headings = _extract_document(raw)
        chapter_title = (
            headings[0] if headings else _document_title_tag(raw)
        ) or f"Глава {len(chapters) + 1}"
        if lines and lines[0].casefold() == chapter_title.casefold():
            lines = lines[1:]  # заголовок уже вынесен в Chapter.title
        content = "\n\n".join(lines).strip()
        if content:
            # chapter_id — путь документа в архиве: устойчивее индекса
            # при переупорядочивании spine при реэкспорте книги.
            chapters.append(Chapter(chapter_title, content, chapter_id=relative))
    if not chapters:
        raise EpubError("EPUB без текстовых документов в spine")
    return EpubBook(title=title or "Без названия", author=author, chapters=tuple(chapters))


def epub_to_text(book: EpubBook) -> str:
    """Склеить главы в единый текст (для статистики/аналитики)."""
    return join_chapters_with_spans(book.chapters)[0]


def _cover_href(opf_raw: bytes) -> tuple[str, str] | None:
    """(href, media-type) обложки из OPF либо None.

    Порядок эвристик: стандартное ``properties="cover-image"`` (EPUB 3),
    затем item с id, начинающимся с ``cover``, затем картинка манифеста,
    в имени файла которой есть ``cover``.
    """
    try:
        root = ElementTree.fromstring(opf_raw)
    except ElementTree.ParseError:
        return None
    items: list[tuple[str, str, str, str]] = []  # id, href, media-type, properties
    for element in root.iter():
        if _local(element.tag) != "item":
            continue
        href = element.get("href")
        if not href:
            continue
        items.append(
            (
                element.get("id", ""),
                href,
                element.get("media-type", ""),
                element.get("properties", ""),
            )
        )
    for _id, href, media_type, properties in items:
        if "cover-image" in properties.lower().split():
            return href, media_type
    for item_id, href, media_type, _props in items:
        if item_id.lower().startswith("cover"):
            return href, media_type
    for _id, href, media_type, _props in items:
        basename = posixpath.basename(href.split("#", 1)[0]).lower()
        if "cover" in basename:
            return href, media_type
    return None


def extract_cover(data: bytes) -> tuple[bytes, str] | None:
    """Байты обложки EPUB и её media-type; None, если обложки нет.

    Никогда не падает (битый архив, DRM, нет OPF) — обложка только
    украшение карточки библиотеки и не должна мешать открытию книги.
    """
    if not is_epub_bytes(data):
        return None
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except (zipfile.BadZipFile, UnicodeDecodeError):
        return None
    infos = archive.infolist()
    names = {posixpath.normpath(info.filename): info for info in infos}
    if "META-INF/encryption.xml" in names:
        return None
    try:
        opf_path = _find_opf_path(archive, {name: name for name in names})
        opf_raw = archive.read(opf_path)
    except (
        EpubError,
        KeyError,
        OSError,
        RuntimeError,
        EOFError,
        zipfile.BadZipFile,
        NotImplementedError,
        zlib.error,
    ):
        return None
    found = _cover_href(opf_raw)
    if found is None:
        return None
    href, media_type = found
    opf_dir = posixpath.dirname(posixpath.normpath(opf_path))
    relative = posixpath.normpath(posixpath.join(opf_dir, unquote(href.split("#", 1)[0])))
    info = names.get(relative)
    if info is None or info.file_size > MAX_COVER_SIZE:
        return None
    try:
        cover = archive.read(info.filename)
    except (
        KeyError,
        OSError,
        RuntimeError,
        EOFError,
        zipfile.BadZipFile,
        NotImplementedError,
        zlib.error,
    ):
        return None
    if not cover:
        return None
    if not media_type:
        extension = posixpath.splitext(relative)[1].lower()
        media_type = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".gif": "image/gif",
            ".webp": "image/webp",
            ".bmp": "image/bmp",
            ".svg": "image/svg+xml",
        }.get(extension, "")
    return cover, media_type
