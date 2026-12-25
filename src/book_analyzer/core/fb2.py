# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Чтение FB2 (FictionBook 2.0) только стандартными средствами Python.

FB2 — XML (обычно UTF-8), иногда упакован в ZIP как ``.fb2.zip``.
Структура: ``description/title-info`` (автор, заголовок, обложка-ссылка),
``body/section`` — главы (секции могут вкладываться), ``binary`` —
base64-данные обложки. Чистое ядро без Qt: результатом являются те же
``Chapter`` модели, что у EPUB, поэтому читалка, аналитика, заметки и
библиотека работают с FB2 точно так же, как с .txt/EPUB.
"""

from __future__ import annotations

import base64
import posixpath
import zipfile
from dataclasses import dataclass
from io import BytesIO
from xml.etree import ElementTree

from .epub import MAX_COVER_SIZE
from .models import Chapter

# Суммарный распакованный размер разумной книги; защита от zip-бомб.
MAX_FB2_UNPACKED_SIZE = 256 * 1024 * 1024


class Fb2Error(ValueError):
    """Файл не является читаемым FB2 (не XML/не ZIP, нет секций…)."""


@dataclass(frozen=True)
class Fb2Book:
    """Распарсенная FB2-книга: метаданные и главы по секциям body."""

    title: str
    author: str
    chapters: tuple[Chapter, ...]
    cover: tuple[bytes, str] | None = None


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _norm_text(element: ElementTree.Element) -> str:
    return " ".join("".join(element.itertext()).split())


def _zip_fb2_member(data: bytes) -> bytes | None:
    """XML байты FB2 из ZIP либо None, если .fb2-внутри нет (или архив бит)."""
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile:
        return None
    infos = archive.infolist()
    if sum(info.file_size for info in infos) > MAX_FB2_UNPACKED_SIZE:
        raise Fb2Error("FB2 слишком большой после распаковки")
    members = [
        info
        for info in infos
        if posixpath.splitext(info.filename)[1].casefold() == ".fb2"
    ]
    if not members:
        return None
    member = max(members, key=lambda info: info.file_size)
    try:
        return archive.read(member.filename)
    except (KeyError, OSError, RuntimeError) as exc:
        raise Fb2Error(f"не читается FB2 в архиве: {exc}") from exc


def is_fb2_bytes(data: bytes) -> bool:
    """Сигнатура FB2: ZIP с .fb2 внутри либо XML-корень FictionBook в начале."""
    if data[:2] == b"PK":
        return _zip_fb2_member(data) is not None
    head = data[:8192].decode("utf-8-sig", errors="ignore")
    return "<FictionBook" in head


def _direct_child(element: ElementTree.Element, name: str) -> ElementTree.Element | None:
    for child in element:
        if _local(child.tag) == name:
            return child
    return None


def _author_name(title_info: ElementTree.Element) -> str:
    author_el = _direct_child(title_info, "author")
    if author_el is None:
        return ""
    parts = []
    for part_name in ("first-name", "middle-name", "last-name"):
        part = _direct_child(author_el, part_name)
        if part is not None:
            text = _norm_text(part)
            if text:
                parts.append(text)
    return " ".join(parts) or _norm_text(author_el)


def _cover_bytes(root: ElementTree.Element, title_info: ElementTree.Element | None) -> tuple[bytes, str] | None:
    """Обложка: coverpage/image → binary по id, base64 → байты (кап 10 МБ)."""
    if title_info is None:
        return None
    coverpage = _direct_child(title_info, "coverpage")
    image = _direct_child(coverpage, "image") if coverpage is not None else None
    if image is None:
        return None
    href = ""
    for attr, value in image.attrib.items():
        if _local(attr) == "href":
            href = value
            break
    if not href.startswith("#"):
        return None
    wanted_id = href[1:]
    for element in root.iter():
        if _local(element.tag) != "binary" or element.get("id") != wanted_id:
            continue
        media_type = element.get("content-type", "")
        try:
            decoded = base64.b64decode("".join((element.text or "").split()))
        except ValueError:
            return None
        if not decoded or len(decoded) > MAX_COVER_SIZE:
            return None
        return decoded, media_type
    return None


def _section_lines(section: ElementTree.Element) -> list[str]:
    """Плоские строки секции: абзацы, подзаголовки, эпиграфы, вложенные секции."""
    lines: list[str] = []
    for child in section:
        name = _local(child.tag)
        if name == "title":
            continue  # заголовок секции вынесен отдельно (у вложенных — строкой ниже)
        if name in ("p", "subtitle"):
            text = _norm_text(child)
            if text:
                lines.append(text)
        elif name in ("epigraph", "dedication", "annotation"):
            for paragraph in child.iter():
                if _local(paragraph.tag) == "p":
                    text = _norm_text(paragraph)
                    if text:
                        lines.append(text)
        elif name == "section":
            nested_title = _section_title(child)
            if nested_title:
                lines.append(nested_title)
            lines.extend(_section_lines(child))
        elif name == "table":
            for row in child.iter():
                if _local(row.tag) == "tr":
                    cells = [
                        _norm_text(cell)
                        for cell in row
                        if _local(cell.tag) in ("td", "th")
                    ]
                    if cells:
                        lines.append(" | ".join(cells))
        elif name == "image":
            alt = " ".join((child.get("alt") or "").split())
            lines.append(f"[изображение: {alt}]" if alt else "[изображение]")
    return lines


def _section_title(section: ElementTree.Element) -> str:
    title_el = _direct_child(section, "title")
    if title_el is None:
        return ""
    parts = [_norm_text(p) for p in title_el if _local(p.tag) == "p"]
    return " ".join(part for part in parts if part) or _norm_text(title_el)


def parse_fb2(data: bytes) -> Fb2Book:
    """Распарсить байты FB2 (.fb2 или .fb2.zip) в книгу с главами по секциям.

    Глава = секция верхнего уровня body; вложенные секции попадают в тело
    родительской главы строкой-заголовком. ``chapter_id`` — id секции,
    если он есть у книги.
    """
    xml_bytes = _zip_fb2_member(data) if data[:2] == b"PK" else data
    if xml_bytes is None:
        raise Fb2Error("не FB2: в ZIP нет .fb2 файла")
    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as exc:
        raise Fb2Error(f"битый XML FB2: {exc}") from exc
    if _local(root.tag) != "fictionbook":
        raise Fb2Error("не FB2: корень документа не FictionBook")

    description = _direct_child(root, "description")
    title_info = _direct_child(description, "title-info") if description is not None else None
    title = ""
    author = ""
    if title_info is not None:
        book_title = _direct_child(title_info, "book-title")
        if book_title is not None:
            title = _norm_text(book_title)
        author = _author_name(title_info)

    chapters: list[Chapter] = []
    for body in root:
        if _local(body.tag) != "body":
            continue
        for section in body:
            if _local(section.tag) != "section":
                continue
            content = "\n\n".join(_section_lines(section)).strip()
            if not content:
                continue
            chapter_title = _section_title(section) or f"Глава {len(chapters) + 1}"
            chapters.append(
                Chapter(
                    chapter_title,
                    content,
                    chapter_id=section.get("id", ""),
                )
            )
    if not chapters:
        raise Fb2Error("FB2 без текстовых разделов (body/section)")
    return Fb2Book(
        title=title or "Без названия",
        author=author,
        chapters=tuple(chapters),
        cover=_cover_bytes(root, title_info),
    )


def fb2_to_text(book: Fb2Book) -> str:
    """Склеить главы в единый текст (для статистики/аналитики)."""
    return "\n\n".join(f"{c.title}\n\n{c.content}" for c in book.chapters)
