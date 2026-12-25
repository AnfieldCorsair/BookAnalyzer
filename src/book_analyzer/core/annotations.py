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
DEFAULT_COLOR = "yellow"
CONTEXT_LENGTH = 40


def now_iso() -> str:
    """Текущий момент UTC в ISO 8601 (портируемый формат таймстампов)."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Annotation:
    """Выделенный фрагмент книги с необязательной заметкой."""

    book_path: str
    chapter_index: int
    quote: str
    prefix: str = ""
    suffix: str = ""
    note: str = ""
    color: str = DEFAULT_COLOR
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
            "chapter_index": self.chapter_index,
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
        color = str(data.get("color") or DEFAULT_COLOR)
        return cls(
            book_path=str(data.get("book_path") or ""),
            chapter_index=int(data.get("chapter_index") or 0),
            quote=str(data.get("quote") or ""),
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


def resolve_anchor(content: str, annotation: Annotation) -> tuple[int, int] | None:
    """Найти актуальную позицию цитаты в (возможно изменившемся) тексте.

    Кандидаты ранжируются совпадением сохранённого контекста вокруг;
    при равенстве — первое вхождение. ``None`` — цитата не находится.
    """
    starts = _occurrences(content, annotation.quote)
    if not starts:
        return None
    end_offset = len(annotation.quote)

    def score(start: int) -> int:
        value = 0
        if annotation.prefix and content[max(0, start - len(annotation.prefix)) : start] == annotation.prefix:
            value += 1
        if annotation.suffix and content[start + end_offset : start + end_offset + len(annotation.suffix)] == annotation.suffix:
            value += 1
        return value

    best = max(starts, key=lambda s: (score(s), -s))
    return best, best + end_offset


def sort_annotations(annotations: list[Annotation]) -> list[Annotation]:
    """Порядок для списка/экспорта: по главе, затем по времени создания."""
    return sorted(
        annotations, key=lambda a: (a.chapter_index, a.created_at, a.id)
    )


def export_markdown(
    annotations: list[Annotation],
    chapter_titles: list[str] | dict[int, str],
    book_title: str,
) -> str:
    """Экспорт заметок книги в Markdown с группировкой по главам."""
    lines = [f"# {book_title}", ""]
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
        lines.append(f"## {title}")
        lines.append("")
        for annotation in grouped[chapter_index]:
            for quote_line in annotation.quote.splitlines() or [annotation.quote]:
                lines.append(f"> {quote_line}")
            if annotation.note.strip():
                lines.append("")
                lines.append(annotation.note.strip())
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
