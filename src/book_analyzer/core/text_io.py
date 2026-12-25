# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Чтение книг: .txt (UTF-8 с fallback на CP1251, как в legacy) и .epub."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .epub import EpubError, epub_to_text, extract_cover, is_epub_bytes, parse_epub
from .models import Chapter

__all__ = [
    "EpubError",
    "LoadedBook",
    "book_id_for_bytes",
    "book_id_for_path",
    "decode_book_bytes",
    "read_book",
    "read_book_bytes",
    "read_book_full",
    "read_book_full_detailed",
]


@dataclass(frozen=True)
class LoadedBook:
    """Результат одного чтения книги с диска — всё, что нужно библиотеке.

    ``format`` — ``"epub"`` или ``"txt"``; ``title``/``author`` только у
    EPUB (из OPF), у .txt библиотека угадывает заголовок по тексту.
    ``cover`` — (байты, media-type) обложки EPUB либо None.
    """

    text: str
    chapters: list[Chapter] | None
    book_id: str
    format: str
    title: str = ""
    author: str = ""
    cover: tuple[bytes, str] | None = None
    size_bytes: int = 0


def book_id_for_bytes(data: bytes) -> str:
    """Устойчивый id книги по содержимому (SHA-256).

    Не зависит от пути: один файл, переименованный/перенесённый, даст
    тот же id и те же заметки. На Android-порту десктопный путь не
    имеет смысла — id содержимого там первичен, путь вторичен.
    """
    return hashlib.sha256(data).hexdigest()


def book_id_for_path(path: str | Path) -> str:
    """``book_id_for_bytes`` по файлу; пустой при ошибке чтения/отсутствии."""
    try:
        return book_id_for_bytes(Path(path).read_bytes())
    except OSError:
        return ""


def decode_book_bytes(data: bytes) -> str:
    """Декодировать байты текстовой книги: UTF-8, при ошибке — CP1251.

    Используется ``utf-8-sig``: BOM в начале UTF-8 файла срезается
    (legacy читал с ``utf-8`` и оставлял ``\\ufeff`` — из-за этого
    заголовок «Глава 1» на первой строке мог не распознаться).
    """
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1251")


def read_book_bytes(data: bytes) -> str:
    """Текст из байтов любого поддерживаемого формата (.txt или .epub)."""
    if is_epub_bytes(data):
        return epub_to_text(parse_epub(data))
    return decode_book_bytes(data)


def read_book(path: str | Path) -> str:
    """Прочитать книгу с диска (.txt: UTF-8 → CP1251; .epub: главы склеены)."""
    return read_book_bytes(Path(path).read_bytes())


def read_book_full(path: str | Path) -> tuple[str, list[Chapter] | None]:
    """(текст, главы-or-None) одним чтением файла.

    Для EPUB главы уже разбиты по spine (``None`` у .txt — их построит
    обычный ``split_chapters`` по ключевому слову).
    """
    data = Path(path).read_bytes()
    if is_epub_bytes(data):
        book = parse_epub(data)
        return epub_to_text(book), list(book.chapters)
    return decode_book_bytes(data), None


def read_book_full_detailed(path: str | Path) -> LoadedBook:
    """``read_book_full`` плюс book_id, метаданные и обложка — одним чтением.

    Библиотека при загрузке книги не перечитывает файл ради хэша,
    заголовка или обложки: всё уже лежит в памяти ``data``.
    """
    data = Path(path).read_bytes()
    book_id = book_id_for_bytes(data)
    if is_epub_bytes(data):
        book = parse_epub(data)
        return LoadedBook(
            text=epub_to_text(book),
            chapters=list(book.chapters),
            book_id=book_id,
            format="epub",
            title=book.title,
            author=book.author,
            cover=extract_cover(data),
            size_bytes=len(data),
        )
    return LoadedBook(
        text=decode_book_bytes(data),
        chapters=None,
        book_id=book_id,
        format="txt",
        size_bytes=len(data),
    )
