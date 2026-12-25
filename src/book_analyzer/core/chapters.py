# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Разбиение текста на главы и поиск по главам.

Единая реализация вместо двух продублированных копий в legacy
(``AnalyticsWindow.parse_chapters_internal`` и
``ReaderWindow.parse_text_by_chapters`` — они отличались только
подписью вводной главы и fallback-заголовком, оба варианта задаются
параметрами).
"""

from __future__ import annotations

import re

from .models import Chapter

CHAPTER_PATTERN_TEMPLATE = r"^\s*{keyword}\s+[\d\.]+"


def split_chapters(
    text: str,
    keyword: str = "глава",
    *,
    intro_title: str = "Вступление",
    empty_title: str = "Весь текст",
) -> list[Chapter]:
    """Разбить текст на главы по шаблону ``^\\s*<keyword>\\s+[\\d\\.]+``.

    Заголовок — строка вида «Глава 12» / «Глава 1.2» (без учёта регистра,
    ``keyword`` экранируется). Текст до первой главы (включая случай, когда
    заголовков нет вовсе) попадает в вводную главу ``intro_title``.
    Fallback-глава ``empty_title`` со всем текстом появляется только
    для пустого текста — как в legacy-аналитике.
    """
    pattern = re.compile(
        rf"^\s*{re.escape(keyword)}\s+[\d\.]+", re.IGNORECASE
    )
    chapters: list[Chapter] = []
    current_title = intro_title
    current_content: list[str] = []

    for line in text.splitlines():
        if pattern.match(line):
            if current_content or current_title != intro_title:
                chapters.append(
                    Chapter(current_title, "\n".join(current_content))
                )
            current_title = line.strip()
            current_content = []
        else:
            current_content.append(line)

    if current_content:
        chapters.append(Chapter(current_title, "\n".join(current_content)))

    return chapters if chapters else [Chapter(empty_title, text)]


def find_occurrences(text: str, query: str) -> list[tuple[int, int]]:
    """Все нерегистрозависимые вхождения подстроки ``query`` как (start, end).

    Поиск подстрочный (без границ слова) — как в legacy-поиске читалки.
    """
    if not query:
        return []
    haystack = text.lower()
    needle = query.lower()
    occurrences: list[tuple[int, int]] = []
    start = 0
    while True:
        index = haystack.find(needle, start)
        if index == -1:
            break
        end = index + len(needle)
        occurrences.append((index, end))
        start = end
    return occurrences


def chapters_containing(chapters: list[Chapter], query: str) -> list[str]:
    """Заголовки глав, чьи тела содержат ``query`` (без учёта регистра).

    Аналогично legacy «глобальному поиску»: проверяются только тела
    глав, заголовки в поиске не участвуют.
    """
    if not query:
        return []
    needle = query.lower()
    return [ch.title for ch in chapters if needle in ch.content.lower()]


def clamp_chapter_index(index: int, chapters: list[Chapter]) -> int:
    """Привести индекс главы к валидному диапазону (0 — при выходе за границы)."""
    if index < 0 or index >= len(chapters):
        return 0
    return index
