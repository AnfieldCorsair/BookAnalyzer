# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Типы данных чистого ядра анализа текста.

Модуль не зависит от UI (ни Qt, ни Tk) — только стандартные dataclasses.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Chapter:
    """Одна глава книги: заголовок и тело (без заголовка).

    ``chapter_id`` — устойчивый идентификатор источника главы: у EPUB —
    путь документа в spine-порядке внутри архива, у .txt —
    ``txt:<нормализованный заголовок>#<порядковый номер>`` (ставит
    ``chapters.split_chapters``). Закладки и аннотации на него опираются
    в первую очередь, чтобы перестановка глав и смена ключевого слова
    разбиения не ломали привязку.
    """

    title: str
    content: str
    chapter_id: str = ""


@dataclass(frozen=True)
class BookStats:
    """Базовая статистика книги (характеризация legacy-поведения)."""

    chars: int
    words: int
    pages_a4: int
    pages_a5: int
    reading_minutes: int


@dataclass(frozen=True)
class DialogueBalance:
    """Баланс авторского текста и диалогов.

    Строка учитывается в ``dialogue_chars`` один раз: либо целиком по
    тире в начале, либо по фрагментам в кавычках «…» (legacy прибавлял
    и то и другое, отчего процент мог превысить 100%).
    """

    dialogue_chars: int
    total_chars: int
    dialogue_percent: float
    author_percent: float


@dataclass(frozen=True)
class WordCount:
    word: str
    count: int


@dataclass(frozen=True)
class SentenceInfo:
    """Одно предложение из топа самых длинных."""

    word_count: int
    chapter_title: str
    text: str

    @property
    def preview(self) -> str:
        return sentence_preview(self.text)


@dataclass(frozen=True)
class Repetition:
    """Близкий повтор слова внутри главы (тавтология)."""

    chapter_title: str
    word: str
    context: str


@dataclass(frozen=True)
class MentionRow:
    chapter_title: str
    counts: tuple[int, ...]


@dataclass(frozen=True)
class MentionTable:
    names: tuple[str, ...]
    rows: tuple[MentionRow, ...]


@dataclass(frozen=True)
class ProofreadIssue:
    """Одно замечание корректора. ``line_number`` — 1-based."""

    kind: str
    context: str
    line_number: int


@dataclass(frozen=True)
class RepetitionScan:
    """Первые повторы (до лимита) и их точное общее число в книге.

    Сканирование не останавливается на лимите: построения контекстов
    пропускаются после лимита, но пары считаются до конца, поэтому
    ``total`` честный — UI показывает «первые N из M» вместо молчаливого
    обрезания и вместо миллионов строк таблицы.
    """

    repetitions: tuple[Repetition, ...]
    total: int

    @property
    def truncated(self) -> bool:
        return self.total > len(self.repetitions)


@dataclass(frozen=True)
class ProofreadScan:
    """Первые замечания корректора (до лимита) и их точное общее число."""

    issues: tuple[ProofreadIssue, ...]
    total: int

    @property
    def truncated(self) -> bool:
        return self.total > len(self.issues)


def join_chapters_with_spans(
    chapters,
) -> tuple[str, tuple[tuple[int, int], ...]]:
    """Склеить главы в текст ``title\\n\\ncontent`` и вернуть спаны тел глав.

    Спаны строятся здесь, при склейке, а не поиском подстроки тела в готовом
    тексте (полировка #21): дубли пустых/одинаковых глав получают точные
    позиции, поиск по ним не путает соседние главы.
    """
    parts: list[str] = []
    spans: list[tuple[int, int]] = []
    pos = 0
    for index, chapter in enumerate(chapters):
        if index:
            parts.append("\n\n")
            pos += 2
        head = f"{chapter.title}\n\n"
        parts.append(head)
        pos += len(head)
        spans.append((pos, pos + len(chapter.content)))
        parts.append(chapter.content)
        pos += len(chapter.content)
    return "".join(parts), tuple(spans)


def sentence_preview(text: str, width: int = 60) -> str:
    """Предпросмотр предложения как в legacy UI: первые ``width`` символов + «...»."""
    return (text[:width] + "...") if len(text) > width else text
