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

# Порядковые числительные в заголовках глав: «Глава первая», «Chapter Two».
_NUMERAL_WORDS = (
    "первая", "первый", "первое", "вторая", "второй", "второе",
    "третья", "третий", "третье", "четвёртая", "четвертая", "четвёртый",
    "четвертое", "четвёртое", "пятая", "пятый", "пятое",
    "шестая", "шестой", "шестое", "седьмая", "седьмой", "седьмое",
    "восьмая", "восьмой", "восьмое", "девятая", "девятый", "девятое",
    "десятая", "десятый", "десятое", "одиннадцатая", "одиннадцатый",
    "двенадцатая", "двенадцатый", "тринадцатая", "тринадцатый",
    "четырнадцатая", "четырнадцатый", "пятнадцатая", "пятнадцатый",
    "шестнадцатая", "шестнадцатый", "семнадцатая", "семнадцатый",
    "восемнадцатая", "восемнадцатый", "девятнадцатая", "девятнадцатый",
    "двадцатая", "двадцатый",
    "first", "second", "third", "fourth", "fifth", "sixth", "seventh",
    "eighth", "ninth", "tenth", "eleventh", "twelfth", "thirteenth",
    "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth",
    "nineteenth", "twentieth",
    "one", "two", "three", "four", "five", "six", "seven", "eight",
    "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
    "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
)
# Номер главы после ключевого слова: цифра (1.2), числительное словом или
# римская цифра (только верхний регистр — иначе «civil» сочтётся римской).
_NUMBER_PATTERN = (
    rf"(?:[\d\.]+|(?:{'|'.join(_NUMERAL_WORDS)})\b|(?-i:[IVXLCDM]{{1,6}}))"
)
CHAPTER_PATTERN_TEMPLATE = r"^\s*{keyword}\s+" + _NUMBER_PATTERN


def _chapter_pattern(keyword: str) -> re.Pattern:
    """Скомпилировать шаблон заголовков для одного или нескольких ключевых слов.

    ``keyword`` — слово или список через запятую/точку с запятой
    (напр. ``"глава, часть"`` из настроек): книги с иерархией
    «Часть → Глава» нарезаются по обеим границам.
    """
    words = [part.strip() for part in re.split(r"[,;]", keyword) if part.strip()]
    if not words:
        words = ["глава"]
    alternation = "|".join(re.escape(word) for word in words)
    return re.compile(rf"^\s*(?:{alternation})\s+{_NUMBER_PATTERN}", re.IGNORECASE)


def split_chapters(
    text: str,
    keyword: str = "глава",
    *,
    intro_title: str = "Вступление",
    empty_title: str = "Весь текст",
) -> list[Chapter]:
    """Разбить текст на главы по шаблону ``^\\s*<keyword>\\s+[\\d\\.]+``.

    Заголовок — строка вида «Глава 12» / «Глава 1.2» / «Глава первая» /
    «Chapter Two» (без учёта регистра; ``keyword`` может перечислять
    несколько слов через запятую или точку с запятой, слова экранируются).
    Текст до первой главы (включая случай, когда
    заголовков нет вовсе) попадает в вводную главу ``intro_title``;
    пустые строки перед первой главой вводную главу не создают, а
    заголовок в самом конце текста даёт последнюю (пустую) главу.
    Fallback-глава ``empty_title`` со всем текстом появляется только
    для пустого текста — как в legacy-аналитике.
    """
    pattern = _chapter_pattern(keyword)
    chapters: list[Chapter] = []
    current_title = intro_title
    current_content: list[str] = []
    seen_heading = False

    def has_content() -> bool:
        return any(line.strip() for line in current_content)

    for line in text.splitlines():
        if pattern.match(line):
            if seen_heading or has_content():
                chapters.append(
                    Chapter(current_title, "\n".join(current_content))
                )
            seen_heading = True
            current_title = line.strip()
            current_content = []
        else:
            current_content.append(line)

    if seen_heading or has_content():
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
