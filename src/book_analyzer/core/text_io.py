# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Чтение книг: декодирование UTF-8 с fallback на CP1251 (как в legacy)."""

from __future__ import annotations

from pathlib import Path


def decode_book_bytes(data: bytes) -> str:
    """Декодировать байты книги: сначала UTF-8, при ошибке — CP1251.

    Поведение повторяет legacy ``BookAnalyzerApp.load_file`` один в один,
    включая то, что BOM не срезается (кодировка ``utf-8``, а не ``utf-8-sig``).
    """
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1251")


def read_book(path: str | Path) -> str:
    """Прочитать .txt-книгу с диска (UTF-8 → CP1251)."""
    return decode_book_bytes(Path(path).read_bytes())
