# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Редактирование текста книги (пост-бета): фильтры вставки и сборка глав.

Чистое ядро без Qt: пользователь вставляет текст из буфера обмена
(например, добытую откуда-то главу) — ``apply_paste_filters`` приводит
его в книжный вид галочками: склейка дефисных переносов, «честные»
кавычки-ёлочки и тире, схлопывание пустых строк, обрезка хвостов.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "PasteFilters",
    "apply_paste_filters",
    "insert_chapter_block",
    "labeled_copy_name",
    "normalize_dashes",
    "normalize_quotes",
    "sanitize_branch_label",
    "unique_copy_path",
]


@dataclass(frozen=True)
class PasteFilters:
    """Галочки очистки вставки: что именно делать с текстом из буфера."""

    join_hyphen_breaks: bool = True  # «сло-\nво» → «слово»
    collapse_blank_lines: bool = True  # ≥3 переводов строки → пустая строка
    trim_line_ends: bool = True  # пробелы/табы в концах строк долой
    normalize_quotes: bool = True  # "…" → «…», вложенные — „…“ / ‚…‘
    normalize_dashes: bool = True  # « - » → « — », «...» → «…»


_LETTER = "A-Za-zА-Яа-яЁё"


def _join_hyphen_breaks(text: str) -> str:
    # Строчная буква после переноса — слово разорвано: дефис и перенос долой.
    text = re.sub(rf"([{_LETTER}])-\n[ \t]*([a-zа-яё])", r"\1\2", text)
    # Заглавная — составное слово: перенос долой, дефис остаётся.
    return re.sub(rf"([{_LETTER}])-\n[ \t]*([A-ZА-ЯЁ])", r"\1-\2", text)


_OPEN_PRECEDERS = frozenset(" \t\n([{«„‘‚—–-")


def _quote_is_opening(text: str, index: int, stack: list[int]) -> bool:
    """Открывающая ли прямая кавычка — по соседям и стеку (эвристика Лебедева).

    Закрывающая: стек непуст и дальше пробел/конец/закрывающая пунктуация.
    Открывающая: перед ней пробел/начало/открывающая пунктуация.
    """
    next_char = text[index + 1] if index + 1 < len(text) else ""
    if stack and (not next_char or next_char.isspace() or next_char in ".,;:!?»)“”"):
        return False
    prev_char = text[index - 1] if index else ""
    return not prev_char or prev_char.isspace() or prev_char in _OPEN_PRECEDERS


# Глифы уровней вложенности: двойные « „ ‚, одинарные ‘ ‚ (русская традиция).
_DOUBLE_OPEN = ["«", "„", "‚"]
_DOUBLE_CLOSE = ["»", "“", "‘"]
_SINGLE_OPEN = ["‘", "‚"]
_SINGLE_CLOSE = ["’", "‘"]


def normalize_quotes(text: str) -> str:
    """Прямые кавычки → типографские: «…» снаружи, „…“ внутри, ‚…‘ глубже.

    Направление каждой прямой кавычки определяется контекстом (соседние
    символы + стек вложенности), поэтому вложенные пары не путаются:
    ``"внешние "внутренние" снова"`` → ``«внешние „внутренние“ снова»``.
    Уже типографские кавычки проходят как есть и ведут стек; апостроф
    внутри слова (``don’t``) — закрывающий, без пары.
    """
    out: list[str] = []
    double_stack: list[int] = []
    single_stack: list[int] = []
    size = len(text)
    for index, char in enumerate(text):
        if char == '"':
            if _quote_is_opening(text, index, double_stack):
                level = len(double_stack)
                double_stack.append(level)
                out.append(_DOUBLE_OPEN[min(level, 2)])
            elif double_stack:
                level = double_stack.pop()
                out.append(_DOUBLE_CLOSE[min(level, 2)])
            else:
                out.append("»")  # одинокая закрывающая — лучшая попытка
        elif char == "«":
            double_stack.append(0)
            out.append(char)
        elif char == "»":
            if double_stack:
                double_stack.pop()
            out.append(char)
        elif char == "„":
            double_stack.append(1)
            out.append(char)
        elif char == "“":
            if double_stack:
                double_stack.pop()
            out.append(char)
        elif char == "'":
            prev_char = text[index - 1] if index else ""
            next_char = text[index + 1] if index + 1 < size else ""
            if prev_char.isalpha() and next_char.isalpha():
                out.append("’")  # апостроф внутри слова — без пары
            elif _quote_is_opening(text, index, single_stack):
                level = len(single_stack)
                single_stack.append(level)
                out.append(_SINGLE_OPEN[min(level, 1)])
            elif single_stack:
                level = single_stack.pop()
                out.append(_SINGLE_CLOSE[min(level, 1)])
            else:
                out.append("’")
        elif char == "‘":
            single_stack.append(0)
            out.append(char)
        elif char == "‚":
            single_stack.append(1)
            out.append(char)
        elif char == "’":
            prev_char = text[index - 1] if index else ""
            next_char = text[index + 1] if index + 1 < size else ""
            if not (prev_char.isalpha() and next_char.isalpha()) and single_stack:
                single_stack.pop()
            out.append(char)
        else:
            out.append(char)
    return "".join(out)


def normalize_dashes(text: str) -> str:
    """Дефисы-«тире» и многоточия: ``- слово`` в начале строки и `` - `` → «—», ``...`` → «…».

    Диапазоны (``10-15``) и дефис внутри слова не трогаются.
    """
    text = re.sub(r"(?m)^-[ \t]+", "— ", text)
    text = re.sub(r"-{2,}", "—", text)
    text = re.sub(r"(^|\s)-(\s|$)", r"\1—\2", text)
    return re.sub(r"\.{3,}", "…", text)


def apply_paste_filters(text: str, filters: PasteFilters) -> str:
    """Применить выбранные фильтры к вставляемому тексту (порядок важен)."""
    result = text.replace("\r\n", "\n").replace("\r", "\n")  # всегда: буфер бывает с CRLF
    if filters.trim_line_ends:
        result = "\n".join(line.rstrip() for line in result.split("\n"))
    if filters.join_hyphen_breaks:
        result = _join_hyphen_breaks(result)
    if filters.normalize_quotes:
        result = normalize_quotes(result)
    if filters.normalize_dashes:
        result = normalize_dashes(result)
    if filters.collapse_blank_lines:
        result = re.sub(r"\n{3,}", "\n\n", result)
    return result


def insert_chapter_block(
    text: str, offset: int, title: str, body: str
) -> tuple[str, int]:
    """Вставить блок главы («Заголовок\\n\\nтело») в ``offset`` с пустыми строками вокруг.

    Возвращает ``(новый текст, позиция курсора после блока)``.
    """
    clamped = max(0, min(offset, len(text)))
    before, after = text[:clamped], text[clamped:]
    if not before or before.endswith("\n\n"):
        prefix = ""
    elif before.endswith("\n"):
        prefix = "\n"
    else:
        prefix = "\n\n"
    block = f"{title}\n\n{body}" if body else title
    if not after or after.startswith("\n\n"):
        suffix = ""
    elif after.startswith("\n"):
        suffix = "\n"
    else:
        suffix = "\n\n"
    new_text = before + prefix + block + suffix + after
    return new_text, clamped + len(prefix) + len(block) + len(suffix)


_ILLEGAL_FILENAME_CHARS = '<>:"/\\|?*'


def sanitize_branch_label(label: str) -> str:
    """Пометка «ветки» для имени файла копии: без запрещённых символов и лишних пробелов."""
    cleaned = "".join("-" if char in _ILLEGAL_FILENAME_CHARS else char for char in label)
    cleaned = " ".join(cleaned.split()).strip(" .-")
    return cleaned[:40]


def labeled_copy_name(stem: str, label: str) -> str:
    """Имя файла копии: ``<stem> — <пометка>`` (пометка пуста → просто stem)."""
    cleaned = sanitize_branch_label(label)
    return f"{stem} — {cleaned}" if cleaned else stem


def unique_copy_path(source: str | Path, label: str) -> Path:
    """Путь копии рядом с оригиналом; при коллизии — суффиксы « (2)», « (3)»…"""
    source_path = Path(source)
    name = labeled_copy_name(source_path.stem, label)
    candidate = source_path.with_name(f"{name}{source_path.suffix}")
    counter = 2
    while candidate.exists():
        candidate = source_path.with_name(f"{name} ({counter}){source_path.suffix}")
        counter += 1
    return candidate
