# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Чтение FB2 (FictionBook 2.0) только стандартными средствами Python.

FB2 — XML (обычно UTF-8, встречаются UTF-16/32 и windows-1251 по
декларации), иногда упакован в ZIP как ``.fb2.zip``.
Структура: ``description/title-info`` (автор, заголовок, обложка-ссылка),
``body/section`` — главы (секции могут вкладываться; body с именем,
кроме основного, — служебные, напр. заметки, в главы не идут),
``binary`` — base64-данные обложки. Чистое ядро без Qt: результатом
являются те же ``Chapter`` модели, что у EPUB, поэтому читалка,
аналитика, заметки и библиотека работают с FB2 точно так же, как
с .txt/EPUB.
"""

from __future__ import annotations

import base64
import posixpath
import re
import zipfile
import zlib
from dataclasses import dataclass
from io import BytesIO
from xml.etree import ElementTree

from .epub import MAX_COVER_SIZE
from .models import Chapter, join_chapters_with_spans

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


def _sniff_xml_encoding(data: bytes) -> str | None:
    """Кодировка XML по BOM или паттерну нулей первых символов; None — обычная."""
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "utf-32"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if len(data) >= 4:
        if data[:4] == b"<\x00\x00\x00":
            return "utf-32-le"
        if data[:4] == b"\x00\x00\x00<":
            return "utf-32-be"
    if len(data) >= 2:
        if data[:2] == b"<\x00":
            return "utf-16-le"
        if data[:2] == b"\x00<":
            return "utf-16-be"
    return None


def _decode_xml_head(data: bytes) -> str:
    """Начало документа текстом для сигнатурной проверки в любой кодировке."""
    encoding = _sniff_xml_encoding(data)
    if encoding is not None:
        return data[:16_384].decode(encoding, errors="ignore")
    return data[:8192].decode("utf-8-sig", errors="ignore")


_DECL_ENCODING_RE = re.compile(r"""encoding\s*=\s*("[^"]*"|'[^']*')""")


def _prepare_xml_bytes(xml_bytes: bytes) -> bytes:
    """Байты для ElementTree: UTF-16/32 декодируем сами и переписываем декларацию.

    Expat отклоняет документ, чья XML-декларация противоречит фактическим
    байтам (UTF-16 с ``encoding="utf-8"``), поэтому снифнутая кодировка
    применяется напрямую, а ``encoding=`` в декларации — в utf-8.
    Остальное (UTF-8, windows-1251 по декларации) отдаём как есть.
    """
    encoding = _sniff_xml_encoding(xml_bytes)
    if encoding is None:
        return xml_bytes
    text = xml_bytes.decode(encoding, errors="replace").lstrip("\ufeff")
    text = _DECL_ENCODING_RE.sub('encoding="utf-8"', text, count=1)
    return text.encode("utf-8")


def _zip_fb2_member(data: bytes) -> bytes | None:
    """XML байты FB2 из ZIP либо None, если .fb2-внутри нет (или архив бит)."""
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except (zipfile.BadZipFile, UnicodeDecodeError):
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
    member = _pick_zip_member(archive, members)
    try:
        return archive.read(member.filename)
    except (
        KeyError,
        OSError,
        RuntimeError,
        EOFError,
        zipfile.BadZipFile,
        NotImplementedError,
        zlib.error,
    ) as exc:
        raise Fb2Error(f"не читается FB2 в архиве: {exc}") from exc


def _title_key(value: str) -> str:
    """Ключ сравнения названия: регистр и не-буквенно-цифровые символы долой."""
    return " ".join(re.sub(r"[^0-9a-zа-яё]+", " ", value.casefold()).split())


def _member_book_title(xml_bytes: bytes) -> str:
    """book-title из title-info кандидата; пусто, если не распарсился."""
    try:
        root = ElementTree.fromstring(_prepare_xml_bytes(xml_bytes))
    except (ElementTree.ParseError, ValueError):
        return ""
    if _local(root.tag) != "fictionbook":
        return ""
    description = _direct_child(root, "description")
    title_info = _direct_child(description, "title-info") if description is not None else None
    if title_info is None:
        return ""
    book_title = _direct_child(title_info, "book-title")
    return _norm_text(book_title) if book_title is not None else ""


def _pick_zip_member(
    archive: zipfile.ZipFile, members: list[zipfile.ZipInfo]
) -> zipfile.ZipInfo:
    """Выбрать .fb2 внутри ZIP: сначала имя файла по title-info, иначе самый большой.

    Архивы с несколькими .fb2 (служебный/дубль рядом с настоящим) раньше
    всегда отдавали самый большой; теперь приоритет — у того, чьё имя
    файла совпадает с названием книги из его же title-info.
    """
    if len(members) == 1:
        return members[0]
    for info in members:
        try:
            raw = archive.read(info.filename)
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
        title_key = _title_key(_member_book_title(raw))
        stem_key = _title_key(posixpath.splitext(posixpath.basename(info.filename))[0])
        if title_key and stem_key and (
            stem_key == title_key or stem_key in title_key or title_key in stem_key
        ):
            return info
    return max(members, key=lambda info: info.file_size)


def is_fb2_bytes(data: bytes) -> bool:
    """Сигнатура FB2: ZIP с .fb2 внутри либо XML-корень FictionBook в начале."""
    if data[:2] == b"PK":
        return _zip_fb2_member(data) is not None
    head = _decode_xml_head(data)
    return "<fictionbook" in head.casefold()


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


def _decode_binary(element: ElementTree.Element) -> tuple[bytes, str] | None:
    """base64 из binary в байты картинки (кап MAX_COVER_SIZE) или None."""
    try:
        decoded = base64.b64decode("".join((element.text or "").split()))
    except ValueError:
        return None
    if not decoded or len(decoded) > MAX_COVER_SIZE:
        return None
    return decoded, element.get("content-type", "")


def _cover_bytes(root: ElementTree.Element, title_info: ElementTree.Element | None) -> tuple[bytes, str] | None:
    """Обложка: coverpage/image → binary по id; иначе первый image/binary.

    Fallback нужен книгам без coverpage (или с битой ссылкой на него):
    первый <binary> с content-type image/* в документе.
    """
    if title_info is not None:
        coverpage = _direct_child(title_info, "coverpage")
        image = _direct_child(coverpage, "image") if coverpage is not None else None
        href = ""
        if image is not None:
            for attr, value in image.attrib.items():
                if _local(attr) == "href":
                    href = value
                    break
        if href.startswith("#"):
            wanted_id = href[1:]
            for element in root.iter():
                if _local(element.tag) == "binary" and element.get("id") == wanted_id:
                    cover = _decode_binary(element)
                    if cover is not None:
                        return cover
                    break
    for element in root.iter():
        if _local(element.tag) != "binary":
            continue
        if not element.get("content-type", "").casefold().startswith("image/"):
            continue
        cover = _decode_binary(element)
        if cover is not None:
            return cover
    return None


def _section_lines(section: ElementTree.Element) -> list[str]:
    """Строки самой секции без вложенных: абзацы, подзаголовки, эпиграфы, таблицы.

    Вложенные <section> обрабатываются отдельно (рекурсия в _append_section_chapters):
    каждая становится собственной главой, а не строкой внутри родителя.
    """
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


def _body_name(body: ElementTree.Element) -> str:
    """Имя body (атрибут name) без учёта регистра и пробелов."""
    for attr, value in body.attrib.items():
        if _local(attr) == "name":
            return value.strip().casefold()
    return ""


def _main_bodies(root: ElementTree.Element) -> list[ElementTree.Element]:
    """Основные тела книги: без имени или name="main".

    Служебные body (name="notes" — комментарии, прочие именованные) в
    главы не идут. Если основных тел нет вовсе (нестандартная книга с
    единственным именованным телом), берём все, кроме notes.
    """
    bodies = [child for child in root if _local(child.tag) == "body"]
    main = [body for body in bodies if _body_name(body) in ("", "main")]
    if main:
        return main
    return [body for body in bodies if _body_name(body) != "notes"]


def _append_section_chapters(
    section: ElementTree.Element, chapters: list[Chapter]
) -> None:
    """Секция — глава; вложенные секции — свои главы следом (pre-order).

    Секция без собственного текста (только вложенные) главы не даёт,
    но рекурсия продолжается. Безымянные получают «Глава N» по порядковому
    номеру в плоском списке.
    """
    content = "\n\n".join(_section_lines(section)).strip()
    if content:
        chapter_title = _section_title(section) or f"Глава {len(chapters) + 1}"
        chapters.append(
            Chapter(chapter_title, content, chapter_id=section.get("id", ""))
        )
    for child in section:
        if _local(child.tag) == "section":
            _append_section_chapters(child, chapters)


def parse_fb2(data: bytes) -> Fb2Book:
    """Распарсить байты FB2 (.fb2 или .fb2.zip) в книгу с главами по секциям.

    Глава = каждая секция основных body (без имени или name="main";
    служебные тела вроде notes пропускаются); вложенные секции
    разворачиваются в свои главы следом за родительской (pre-order).
    ``chapter_id`` — id секции, если он есть у книги.
    """
    xml_bytes = _zip_fb2_member(data) if data[:2] == b"PK" else data
    if xml_bytes is None:
        raise Fb2Error("не FB2: в ZIP нет .fb2 файла")
    try:
        root = ElementTree.fromstring(_prepare_xml_bytes(xml_bytes))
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
    try:
        for body in _main_bodies(root):
            for section in body:
                if _local(section.tag) == "section":
                    _append_section_chapters(section, chapters)
    except RecursionError as exc:
        raise Fb2Error("FB2: слишком глубокая вложенность секций") from exc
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
    return join_chapters_with_spans(book.chapters)[0]
