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
    "первая",
    "первый",
    "первое",
    "вторая",
    "второй",
    "второе",
    "третья",
    "третий",
    "третье",
    "четвёртая",
    "четвертая",
    "четвёртый",
    "четвертое",
    "четвёртое",
    "пятая",
    "пятый",
    "пятое",
    "шестая",
    "шестой",
    "шестое",
    "седьмая",
    "седьмой",
    "седьмое",
    "восьмая",
    "восьмой",
    "восьмое",
    "девятая",
    "девятый",
    "девятое",
    "десятая",
    "десятый",
    "десятое",
    "одиннадцатая",
    "одиннадцатый",
    "двенадцатая",
    "двенадцатый",
    "тринадцатая",
    "тринадцатый",
    "четырнадцатая",
    "четырнадцатый",
    "пятнадцатая",
    "пятнадцатый",
    "шестнадцатая",
    "шестнадцатый",
    "семнадцатая",
    "семнадцатый",
    "восемнадцатая",
    "восемнадцатый",
    "девятнадцатая",
    "девятнадцатый",
    "двадцатая",
    "двадцатый",
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
    "eleventh",
    "twelfth",
    "thirteenth",
    "fourteenth",
    "fifteenth",
    "sixteenth",
    "seventeenth",
    "eighteenth",
    "nineteenth",
    "twentieth",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
    "twenty",
)
# Номер главы после ключевого слова: цифра (1.2), числительное словом или
# римская цифра (только верхний регистр — иначе «civil» сочтётся римской).
_NUMBER_PATTERN = rf"(?:[\d\.]+|(?:{'|'.join(_NUMERAL_WORDS)})\b|(?-i:[IVXLCDM]{{1,6}}))"
CHAPTER_PATTERN_TEMPLATE = r"^\s*{keyword}\s+" + _NUMBER_PATTERN


# Режимы разбиения на главы (настройка toc_mode): auto — прежние эвристики
# по маркерам с номером; markers — только целые строки-маркеры; blank —
# короткие строки между пустыми; regex — пользовательский шаблон строки.
TOC_MODES = ("auto", "markers", "blank", "regex")


def _keyword_words(keyword) -> list[str]:
    """Ключевые слова из строки (через запятую/точку с запятой) или списка."""
    if isinstance(keyword, str):
        words = [part.strip() for part in re.split(r"[,;]", keyword) if part.strip()]
    else:
        words = [str(part).strip() for part in keyword if str(part).strip()]
    return words or ["глава"]


def _chapter_pattern(keyword) -> re.Pattern:
    """Скомпилировать шаблон заголовков для одного или нескольких ключевых слов.

    ``keyword`` — слово, список через запятую/точку с запятой
    (напр. ``"глава, часть"``) или готовый список настроек
    ``keywords``: книги с иерархией «Часть → Глава» нарезаются по обеим
    границам.
    """
    alternation = "|".join(re.escape(word) for word in _keyword_words(keyword))
    return re.compile(rf"^\s*(?:{alternation})\s+{_NUMBER_PATTERN}", re.IGNORECASE)


def _markers_pattern(keyword) -> re.Pattern:
    """Строгий маркер: строка целиком — «Глава 12» с необязательным подзаголовком."""
    alternation = "|".join(re.escape(word) for word in _keyword_words(keyword))
    return re.compile(
        rf"^\s*(?:{alternation})\s+{_NUMBER_PATTERN}(?:\s*[:.\-\u2014]\s*\S.*)?\s*$",
        re.IGNORECASE,
    )


def _compile_user_pattern(pattern: str | None) -> re.Pattern | None:
    if not pattern or not pattern.strip():
        return None
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error:
        return None


def _is_blank_line_heading(lines: list[str], index: int) -> bool:
    """Режим blank: короткая строка между пустыми (или краями текста)."""
    line = lines[index]
    stripped = line.strip()
    if not stripped or len(stripped) > 100 or len(stripped.split()) > 10:
        return False
    if stripped[-1] in ".,!?;":
        return False
    prev_blank = index == 0 or not lines[index - 1].strip()
    next_blank = index == len(lines) - 1 or not lines[index + 1].strip()
    return prev_blank and next_blank


def split_chapters(
    text: str,
    keyword="глава",
    *,
    intro_title: str = "Вступление",
    empty_title: str = "Весь текст",
    mode: str = "auto",
    pattern: str | None = None,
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
    ``mode`` выбирает оглавление: ``auto`` (эвристика выше), ``markers``
    (только целые строки-маркеры с номером), ``blank`` (короткие строки
    между пустыми), ``regex`` (строки под пользовательский ``pattern``;
    битый шаблон откатывается в ``auto``). ``keyword`` — строка или
    список слов (настройка ``keywords``).
    """
    lines = text.splitlines()
    effective_mode = mode if mode in TOC_MODES else "auto"
    marker_re = _chapter_pattern(keyword) if effective_mode == "auto" else None
    strict_re = _markers_pattern(keyword) if effective_mode == "markers" else None
    user_re = _compile_user_pattern(pattern) if effective_mode == "regex" else None
    if effective_mode == "regex" and user_re is None:
        effective_mode, marker_re = "auto", _chapter_pattern(keyword)

    def is_heading(index: int, line: str) -> bool:
        if effective_mode == "blank":
            return _is_blank_line_heading(lines, index)
        if effective_mode == "regex":
            return user_re is not None and user_re.search(line) is not None
        if effective_mode == "markers":
            return strict_re is not None and strict_re.match(line) is not None
        return marker_re is not None and marker_re.match(line) is not None

    chapters: list[Chapter] = []
    current_title = intro_title
    current_content: list[str] = []
    seen_heading = False

    def has_content() -> bool:
        return any(line.strip() for line in current_content)

    for index, line in enumerate(lines):
        if is_heading(index, line):
            if seen_heading or has_content():
                chapters.append(Chapter(current_title, "\n".join(current_content)))
            seen_heading = True
            current_title = line.strip()
            current_content = []
        else:
            current_content.append(line)

    if seen_heading or has_content():
        chapters.append(Chapter(current_title, "\n".join(current_content)))

    result = chapters if chapters else [Chapter(empty_title, text)]
    return _with_txt_ids(result)


def _normalize_heading(title: str) -> str:
    """Канонический заголовок для устойчивого id txt-главы."""
    return " ".join(title.casefold().split()).strip(" .:-—–")


def _with_txt_ids(chapters: list[Chapter]) -> list[Chapter]:
    """Проставить txt-главам ``chapter_id``: нормализованный заголовок + порядковый номер.

    Идентификатор не зависит от ключевого слова разбиения и позиции
    главы в списке: смена keyword, сохраняющая те же заголовки,
    оставляет id прежними (в отличие от голого индекса), а одинаковые
    заголовки («Глава 1» дважды) различаются номером. Заметки и
    закладки на таких id переживают переразбиение книги.
    """
    seen: dict[str, int] = {}
    result: list[Chapter] = []
    for chapter in chapters:
        base = _normalize_heading(chapter.title) or "chapter"
        ordinal = seen.get(base, 0)
        seen[base] = ordinal + 1
        result.append(Chapter(chapter.title, chapter.content, chapter_id=f"txt:{base}#{ordinal}"))
    return result


# EPUB с «файлом на абзац» даёт сотни микроглав: оглавление читалки и
# таблицы аналитики от этого не читаются. Сверх порога соседние главы
# показываются группами примерно по MAX_GROUPED_CHAPTERS групп; сами
# главы при этом не склеиваются (группировка — только представление).
MAX_UNGROUPED_CHAPTERS = 200
MAX_GROUPED_CHAPTERS = 50


def chapter_groups(
    count: int,
    *,
    max_ungrouped: int = MAX_UNGROUPED_CHAPTERS,
    max_groups: int = MAX_GROUPED_CHAPTERS,
) -> list[tuple[int, int]]:
    """Диапазоны индексов глав ``[(первая, последняя), ...]`` для компактного списка.

    До ``max_ungrouped`` глав каждая — своя группа; выше главы идут
    равными отрезками, чтобы групп оказалось не больше ``max_groups``.
    """
    if count <= max_ungrouped:
        return [(index, index) for index in range(count)]
    group_size = -(-count // max_groups)  # ceil
    return [(start, min(start + group_size, count) - 1) for start in range(0, count, group_size)]


def group_micro_chapters(chapters: list[Chapter]) -> list[Chapter]:
    """Склеить микроглавы в группы «Главы N–M» (представление для аналитики).

    Читалка группировки не использует для текста (главы остаются как
    есть, с устойчивыми chapter_id) — ей хватает ``chapter_groups``
    для оглавления; здесь группы — настоящие склеенные главы таблиц.
    """
    groups = chapter_groups(len(chapters))
    if all(first == last for first, last in groups):
        return list(chapters)
    grouped: list[Chapter] = []
    for first, last in groups:
        if first == last:
            grouped.append(chapters[first])
            continue
        title = f"Главы {first + 1}–{last + 1}"
        content = "\n\n".join(chapters[i].content for i in range(first, last + 1))
        grouped.append(Chapter(title, content))
    return grouped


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
