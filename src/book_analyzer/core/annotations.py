# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Заметки и выделения в книге: доменная модель и якоря цитат.

Чистая логика без UI и файловой системы — модель, поиск цитаты в тексте
главы и экспорт в Markdown. Аннотация привязана не к смещениям курсора,
а к цитате с контекстом (``prefix``/``suffix``): так она переживает
пересохранение документа и переносится между платформами. Эта модель и
формат JSON-стора (`book_analyzer.annotations_store`) задуманы как
спецификация для будущего Android-порта (та же структура полей —
`id/book/chapter/quote/context/note/color/timestamps`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# Именованные цвета выделений; UI мапит ключи в QColor.
HIGHLIGHT_COLORS = ("yellow", "green", "blue", "pink")
HIGHLIGHT_COLOR_LABELS = {
    "yellow": "Жёлтый",
    "green": "Зелёный",
    "blue": "Синий",
    "pink": "Розовый",
}
DEFAULT_COLOR = "yellow"
CONTEXT_LENGTH = 40
# Выделение длиннее этого разумного порога не создаём: оно раздувает стор
# и замедляет поиск цитаты. UI предупреждает пользователя.
MAX_QUOTE_LENGTH = 2000


def now_iso() -> str:
    """Текущий момент UTC в ISO 8601 (портируемый формат таймстампов)."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Annotation:
    """Выделенный фрагмент книги с необязательной заметкой.

    Привязка к книге — ``book_id`` (хэш содержимого) в первую очередь и
    ``book_path`` для легаси/отладки; к главе — ``chapter_id`` (у EPUB
    путь документа в архиве) в первую очередь и ``chapter_index`` как
    запасной/легаси вариант. Позиционные индексы ломаются при
    переупорядочивании spine — устойчивые id нет.
    """

    book_path: str
    chapter_index: int
    quote: str
    prefix: str = ""
    suffix: str = ""
    note: str = ""
    color: str = DEFAULT_COLOR
    book_id: str = ""
    chapter_id: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    def touch(self, note: str | None = None, color: str | None = None) -> None:
        if note is not None:
            self.note = note
        if color in HIGHLIGHT_COLORS:
            self.color = color
        self.updated_at = now_iso()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "book_path": self.book_path,
            "book_id": self.book_id,
            "chapter_index": self.chapter_index,
            "chapter_id": self.chapter_id,
            "quote": self.quote,
            "prefix": self.prefix,
            "suffix": self.suffix,
            "note": self.note,
            "color": self.color,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Annotation:
        """Собрать модель из словаря стора.

        Бросает ``ValueError`` (для не-словаря — ``TypeError``) на мусоре,
        который нельзя починить молча:
        пустая/отсутствующая цитата, нечисловой/отрицательный/bool
        ``chapter_index``. Остальные поля толерантны (неизвестный цвет →
        дефолтный, отсутствующие id/таймстампы генерируются). Решение
        «пропустить битую запись» — за вызывающим стором.
        """
        if not isinstance(data, dict):
            raise TypeError(f"annotation payload is not a mapping: {type(data)!r}")
        quote = str(data.get("quote") or "")
        if not quote.strip():
            raise ValueError("annotation without quote")
        raw_index = data.get("chapter_index", 0)
        if isinstance(raw_index, bool) or (
            isinstance(raw_index, float) and not raw_index.is_integer()
        ):
            raise ValueError(f"invalid chapter_index: {raw_index!r}")
        try:
            chapter_index = int(raw_index)  # "2" допустим, "мусор" — нет
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid chapter_index: {raw_index!r}") from exc
        if chapter_index < 0:
            raise ValueError(f"negative chapter_index: {chapter_index}")
        color = str(data.get("color") or DEFAULT_COLOR)
        return cls(
            book_path=str(data.get("book_path") or ""),
            book_id=str(data.get("book_id") or ""),
            chapter_index=chapter_index,
            chapter_id=str(data.get("chapter_id") or ""),
            quote=quote,
            prefix=str(data.get("prefix") or ""),
            suffix=str(data.get("suffix") or ""),
            note=str(data.get("note") or ""),
            color=color if color in HIGHLIGHT_COLORS else DEFAULT_COLOR,
            id=str(data.get("id") or uuid.uuid4().hex),
            created_at=str(data.get("created_at") or now_iso()),
            updated_at=str(data.get("updated_at") or now_iso()),
        )


def _occurrences(content: str, quote: str) -> list[int]:
    starts: list[int] = []
    if not quote:
        return starts
    start = content.find(quote)
    while start >= 0:
        starts.append(start)
        start = content.find(quote, start + 1)
    return starts


def create_anchor(
    content: str, quote: str, near: int = 0
) -> tuple[int, int, str, str] | None:
    """Найти цитату в тексте главы; вернуть (start, end, prefix, suffix).

    Из всех вхождений выбирается ближайшее к ``near`` (позиции курсора при
    создании). ``None`` — цитата не найдена (пустая или текст изменился).
    """
    cleaned = quote.strip()
    if not cleaned:
        return None
    starts = _occurrences(content, cleaned)
    if not starts:
        return None
    start = min(starts, key=lambda s: abs(s - near))
    end = start + len(cleaned)
    prefix = content[max(0, start - CONTEXT_LENGTH) : start]
    suffix = content[end : end + CONTEXT_LENGTH]
    return start, end, prefix, suffix


def _common_prefix_length(left: str, right: str) -> int:
    limit = min(len(left), len(right))
    index = 0
    while index < limit and left[index] == right[index]:
        index += 1
    return index


def _common_suffix_length(left: str, right: str) -> int:
    limit = min(len(left), len(right))
    index = 0
    while index < limit and left[-1 - index] == right[-1 - index]:
        index += 1
    return index


def _context_score(
    content: str, start: int, end: int, annotation: Annotation
) -> int:
    """Совпадение сохранённого контекста вокруг кандидата.

    Считается посимвольно (общий суффикс префикса + общий префикс
    суффикса): правка текста внутри окрестности не обнуляет счёт, а лишь
    снижает его — поэтому при повторах цитаты выбирается всё ещё та,
    чья окрестность ближе к исходной.
    """
    actual_prefix = content[max(0, start - CONTEXT_LENGTH) : start]
    actual_suffix = content[end : end + CONTEXT_LENGTH]
    return _common_suffix_length(annotation.prefix, actual_prefix) + (
        _common_prefix_length(annotation.suffix, actual_suffix)
    )


def resolve_anchor(content: str, annotation: Annotation) -> tuple[int, int] | None:
    """Найти актуальную позицию цитаты в (возможно изменившемся) тексте.

    Кандидаты ранжируются частичным совпадением сохранённого контекста
    вокруг (см. ``_context_score``); при равенстве — первое вхождение.
    ``None`` — цитата не находится.
    """
    starts = _occurrences(content, annotation.quote)
    if not starts:
        return None
    end_offset = len(annotation.quote)
    best = max(
        starts,
        key=lambda s: (_context_score(content, s, s + end_offset, annotation), -s),
    )
    return best, best + end_offset


def _normalize_whitespace(text: str) -> str:
    """Схлопнуть все пробельные прогоны в одиночные пробелы."""
    return " ".join(text.split())


def find_duplicate(
    annotations: list[Annotation], chapter_index: int, quote: str
) -> Annotation | None:
    """Существующая аннотация с той же цитатой в той же главе, если есть.

    Сравнение — после нормализации пробелов: фраза, отличающаяся лишь
    отступами/переносами строк, дублем не плодит вторую заметку.
    Фильтрацию по книге делает вызывающий (стор нормализует пути).
    """
    cleaned = _normalize_whitespace(quote)
    if not cleaned:
        return None
    for annotation in annotations:
        if (
            annotation.chapter_index == chapter_index
            and _normalize_whitespace(annotation.quote) == cleaned
        ):
            return annotation
    return None


def sort_annotations(annotations: list[Annotation]) -> list[Annotation]:
    """Порядок для списка/экспорта: по главе, затем по времени создания."""
    return sorted(
        annotations, key=lambda a: (a.chapter_index, a.created_at, a.id)
    )


def _heading_text(title: str) -> str:
    """Однострочный безопасный заголовок: без переводов строк и без
    ведущих ``#``, которые превратили бы текст книги в структуру."""
    text = " ".join(str(title).split()) or "Без названия"
    leading = len(text) - len(text.lstrip("#"))
    if leading:
        text = "\\#" * leading + text[leading:]
    return text


def export_markdown(
    annotations: list[Annotation],
    chapter_titles: list[str] | dict[int, str],
    book_title: str,
) -> str:
    """Экспорт заметок книги в Markdown с группировкой по главам.

    Цвет выделения пишется строкой-пометкой (Markdown фон не умеет),
    заголовки экранируются от инъекции структуры (см. ``_heading_text``).
    """
    lines = [f"# {_heading_text(book_title)}", ""]
    grouped: dict[int, list[Annotation]] = {}
    for annotation in sort_annotations(annotations):
        grouped.setdefault(annotation.chapter_index, []).append(annotation)
    for chapter_index in sorted(grouped):
        if isinstance(chapter_titles, dict):
            title = chapter_titles.get(chapter_index, f"Глава {chapter_index + 1}")
        elif 0 <= chapter_index < len(chapter_titles):
            title = chapter_titles[chapter_index]
        else:
            title = f"Глава {chapter_index + 1}"
        lines.append(f"## {_heading_text(title)}")
        lines.append("")
        for annotation in grouped[chapter_index]:
            for quote_line in annotation.quote.splitlines() or [annotation.quote]:
                lines.append(f"> {quote_line}")
            color_label = HIGHLIGHT_COLOR_LABELS.get(
                annotation.color, annotation.color
            )
            lines.append("")
            lines.append(f"*Цвет выделения: {color_label}*")
            if annotation.note.strip():
                lines.append("")
                lines.append(annotation.note.strip())
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
