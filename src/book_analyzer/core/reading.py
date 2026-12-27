# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Журнал чтения: сегменты по главам и статистика поверх сессий.

Чистое ядро (волна B): читалка пишет сегменты (глава, время, пройденные
слова от/до в абсолютных координатах книги), а агрегаты — дни, серии,
цели, итоги по книгам — считаются здесь из списка сессий. Запись на
диск — ``reading_store`` рядом с конфигом; домен не знает ни про Qt,
ни про файловую систему, поэтому переносится на Android-порт как есть.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from itertools import pairwise

__all__ = [
    "READING_IDLE_TIMEOUT_SECONDS",
    "DayReadingStats",
    "ReadingBookStats",
    "ReadingOverview",
    "ReadingSegment",
    "ReadingSession",
    "book_reading_totals",
    "current_reading_streak",
    "daily_reading_stats",
    "parse_iso_datetime",
    "reading_overview",
    "reading_pause_end",
    "reading_series",
]

_FINISHED_FRACTION = 0.97  # сегмент в последней главе не раньше этой доли — «закончена»
_FINISHED_MIN_FINALE_SECONDS = 30.0  # минимум активного времени в финале (#25)

READING_IDLE_TIMEOUT_SECONDS = 120.0  # простой без действий дольше — пауза в журнале


def reading_pause_end(
    last_activity: datetime,
    now: datetime,
    timeout_seconds: float = READING_IDLE_TIMEOUT_SECONDS,
) -> datetime:
    """Момент закрытия сегмента при уходе в паузу (бета: pause-aware журнал).

    Не позже ``last_activity + timeout``: «хвост» простоя сверх тайм-аута не
    попадает в активное время, а чтение страницы без действий короче
    тайм-аута (человек ещё читает) засчитывается целиком.
    """
    return min(now, last_activity + timedelta(seconds=timeout_seconds))


def parse_iso_datetime(value: str) -> datetime | None:
    """ISO-отметка в aware datetime (UTC), или None при битом значении."""
    if not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _as_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(0, value)


def _as_str(value: object) -> str:
    return value if isinstance(value, str) else ""


@dataclass(frozen=True)
class ReadingSegment:
    """Один непрерывный отрезок внутри главы за сессию.

    ``word_from``/``word_to`` — абсолютные позиции в книге (слова от её
    начала): по ним честно считаются пройденные слова, самый дальний
    рубеж и процент книги, независимо от режима чтения.
    """

    chapter_index: int
    started_at: str
    ended_at: str
    word_from: int
    word_to: int

    @property
    def duration_seconds(self) -> float:
        start = parse_iso_datetime(self.started_at)
        end = parse_iso_datetime(self.ended_at)
        if start is None or end is None:
            return 0.0
        return max(0.0, (end - start).total_seconds())

    @property
    def words_read(self) -> int:
        return max(0, self.word_to - self.word_from)

    def to_dict(self) -> dict:
        return {
            "chapter_index": self.chapter_index,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "word_from": self.word_from,
            "word_to": self.word_to,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ReadingSegment:
        if not isinstance(data, dict):
            raise TypeError("сегмент не словарь")
        return cls(
            chapter_index=_as_int(data.get("chapter_index")),
            started_at=_as_str(data.get("started_at")),
            ended_at=_as_str(data.get("ended_at")),
            word_from=_as_int(data.get("word_from")),
            word_to=_as_int(data.get("word_to")),
        )


@dataclass(frozen=True)
class ReadingSession:
    """Одна сессия читалки: от открытия до ухода со страницы."""

    id: str
    book_id: str
    path: str
    title: str
    started_at: str
    ended_at: str
    book_words: int
    chapter_count: int
    segments: tuple[ReadingSegment, ...] = ()
    author: str = ""  # из LoadedBook (#25); у старых записей пусто

    @property
    def duration_seconds(self) -> float:
        """Стены-сессии (открыл→ушёл); сегменты могут не покрывать паузы."""
        start = parse_iso_datetime(self.started_at)
        end = parse_iso_datetime(self.ended_at)
        if start is None or end is None:
            return 0.0
        return max(0.0, (end - start).total_seconds())

    @property
    def active_seconds(self) -> float:
        """Время внутри сегментов (без пауз между ними заметно не отличается)."""
        return sum(segment.duration_seconds for segment in self.segments)

    @property
    def words_read(self) -> int:
        return sum(segment.words_read for segment in self.segments)

    @property
    def furthest_word(self) -> int:
        return max((segment.word_to for segment in self.segments), default=0)

    @property
    def is_finished(self) -> bool:
        """Сессия честно дочитала книгу до финала (#25).

        Условия, кроме ≥97% книги в последней главе: прогресс внутри сессии
        монотонный (сегменты по времени не отматываются назад по книге и
        сессия заканчивается в финале — «прыгнул в конец и вернулся» не
        засчитывается) и активное время в последней главе не меньше
        ``_FINISHED_MIN_FINALE_SECONDS`` (случайно открытый финал — не финиш).
        """
        if self.book_words <= 0 or self.chapter_count <= 0:
            return False
        last = self.chapter_count - 1
        threshold = self.book_words * _FINISHED_FRACTION
        finale = [s for s in self.segments if s.chapter_index == last]
        if not any(s.word_to >= threshold for s in finale):
            return False
        if sum(s.duration_seconds for s in finale) < _FINISHED_MIN_FINALE_SECONDS:
            return False
        timed = [
            s for s in self.segments if parse_iso_datetime(s.started_at) is not None
        ]
        if len(timed) != len(self.segments):
            return False  # без валидных отметок монотонность не доказать
        ordered = sorted(timed, key=lambda s: s.started_at)
        if any(b.word_from < a.word_from for a, b in pairwise(ordered)):
            return False
        return bool(ordered) and ordered[-1].chapter_index == last

    @property
    def progress_fraction(self) -> float:
        if self.book_words <= 0:
            return 0.0
        return min(1.0, self.furthest_word / self.book_words)

    @property
    def key(self) -> str:
        """Ключ книги в агрегатах: book_id, а без него (старые записи) — путь."""
        return self.book_id or self.path

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "book_id": self.book_id,
            "path": self.path,
            "title": self.title,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "book_words": self.book_words,
            "chapter_count": self.chapter_count,
            "segments": [segment.to_dict() for segment in self.segments],
            "author": self.author,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ReadingSession:
        if not isinstance(data, dict):
            raise TypeError("сессия не словарь")
        raw_segments = data.get("segments")
        segments: list[ReadingSegment] = []
        if isinstance(raw_segments, list):
            for raw in raw_segments:
                try:
                    segments.append(ReadingSegment.from_dict(raw))
                except (TypeError, ValueError):
                    continue  # битый сегмент пропускаем, сессию сохраняем
        return cls(
            id=_as_str(data.get("id")),
            book_id=_as_str(data.get("book_id")),
            path=_as_str(data.get("path")),
            title=_as_str(data.get("title")),
            started_at=_as_str(data.get("started_at")),
            ended_at=_as_str(data.get("ended_at")),
            book_words=_as_int(data.get("book_words")),
            chapter_count=_as_int(data.get("chapter_count")),
            segments=tuple(segments),
            author=_as_str(data.get("author")),
        )


@dataclass(frozen=True)
class DayReadingStats:
    """Итог одного календарного дня: сегменты разрезаются по локальным полуночам (#25)."""

    date: str  # YYYY-MM-DD в локальной зоне вызывающего
    seconds: float = 0.0
    words: int = 0
    sessions: int = 0
    books: frozenset[str] = field(default_factory=frozenset)

    @property
    def minutes(self) -> float:
        return self.seconds / 60.0


@dataclass(frozen=True)
class ReadingBookStats:
    """Сводка по одной книге поверх всех её сессий."""

    key: str
    title: str
    author: str = ""
    seconds: float = 0.0
    words: int = 0
    sessions: int = 0
    furthest_word: int = 0
    book_words: int = 0
    finished: bool = False
    last_read_at: str = ""

    @property
    def minutes(self) -> float:
        return self.seconds / 60.0

    @property
    def progress_fraction(self) -> float:
        if self.book_words <= 0:
            return 0.0
        return min(1.0, self.furthest_word / self.book_words)


@dataclass(frozen=True)
class ReadingOverview:
    """Шапка страницы статистики: всё одним взглядом."""

    total_seconds: float
    total_words: int
    session_count: int
    books_opened: int
    books_finished: int
    days_read: int
    streak: int
    today: DayReadingStats

    @property
    def total_minutes(self) -> float:
        return self.total_seconds / 60.0


def _local_date(moment: datetime, tz) -> date:
    return moment.astimezone(tz).date() if tz is not None else moment.date()


def _segment_day_pieces(segment: ReadingSegment, tz):
    """Разрезать сегмент по локальным полуночам (#25).

    Даёт ``(день, секунды, слова)`` на каждый календарный кусок: время —
    по факту, слова делятся пропорционально времени (остаток — последнему
    куску). Зона — ``tz`` или собственная зона сегмента (сессии хранят
    смещение зоны читающего, см. ``ReaderWindow._now_iso``).
    """
    start = parse_iso_datetime(segment.started_at)
    if start is None:
        return
    zone = tz if tz is not None else start.tzinfo
    end = parse_iso_datetime(segment.ended_at)
    if end is None or end <= start:
        yield (_local_date(start, zone).isoformat(), segment.duration_seconds, segment.words_read)
        return
    total_seconds = (end - start).total_seconds()
    total_words = segment.words_read
    cursor = start.astimezone(zone)
    end_local = end.astimezone(zone)
    pieces: list[tuple[str, float]] = []
    while cursor < end_local:
        # Граница дня в зоне куска: полночь следующих суток тем же tzinfo.
        next_day = cursor.date() + timedelta(days=1)
        midnight = datetime(
            next_day.year, next_day.month, next_day.day, tzinfo=cursor.tzinfo
        )
        piece_end = min(midnight, end_local)
        pieces.append((cursor.date().isoformat(), (piece_end - cursor).total_seconds()))
        cursor = piece_end
    assigned = 0
    for index, (day, seconds) in enumerate(pieces):
        if index == len(pieces) - 1:
            words = total_words - assigned
        else:
            words = round(total_words * seconds / total_seconds) if total_seconds else 0
            assigned += words
        yield (day, seconds, words)


def daily_reading_stats(
    sessions: Iterable[ReadingSession], *, tz=None
) -> dict[str, DayReadingStats]:
    """Дни (локальные даты) → время/слова/сессии/книги. Пустые дни отсутствуют.

    Сегмент, перешагнувший локальную полночь, атрибутируется обоим дням
    пропорционально (#25); сессия при этом считается в обоих днях по разу.
    """
    accumulated: dict[str, dict] = {}
    counted_sessions: set[tuple[str, str]] = set()  # (id сессии, день)
    for session in sessions:
        for segment in session.segments:
            for day, seconds, words in _segment_day_pieces(segment, tz):
                entry = accumulated.setdefault(
                    day, {"seconds": 0.0, "words": 0, "sessions": 0, "books": set()}
                )
                entry["seconds"] += seconds
                entry["words"] += words
                entry["books"].add(session.key)
                marker = (session.id, day)
                if marker not in counted_sessions:
                    counted_sessions.add(marker)
                    entry["sessions"] += 1
    return {
        day: DayReadingStats(
            date=day,
            seconds=entry["seconds"],
            words=entry["words"],
            sessions=entry["sessions"],
            books=frozenset(entry["books"]),
        )
        for day, entry in accumulated.items()
    }


def reading_series(
    sessions: Iterable[ReadingSession], *, today: date, days: int = 30, tz=None
) -> list[DayReadingStats]:
    """Ряд из ``days`` дней, заканчивающийся сегодня; нули заполнены."""
    daily = daily_reading_stats(sessions, tz=tz)
    series: list[DayReadingStats] = []
    for offset in range(days - 1, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        series.append(daily.get(day, DayReadingStats(date=day)))
    return series


def _day_qualifies(stats: DayReadingStats | None, goal_minutes: int) -> bool:
    if stats is None or stats.seconds <= 0:
        return False
    return goal_minutes <= 0 or stats.minutes >= goal_minutes


def current_reading_streak(
    sessions: Iterable[ReadingSession],
    *,
    today: date,
    goal_minutes: int = 0,
    tz=None,
) -> int:
    """Серия дней подряд с чтением (сегодня без цели не рвёт серию — grace до вчера)."""
    daily = daily_reading_stats(sessions, tz=tz)
    cursor = today
    if not _day_qualifies(daily.get(cursor.isoformat()), goal_minutes):
        cursor = today - timedelta(days=1)  # сегодня ещё можно успеть
    streak = 0
    while _day_qualifies(daily.get(cursor.isoformat()), goal_minutes):
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def book_reading_totals(
    sessions: Iterable[ReadingSession],
) -> dict[str, ReadingBookStats]:
    """Книга (book_id или путь) → суммарное время/слова/сессии/ рубеж/финиш."""
    totals: dict[str, ReadingBookStats] = {}
    latest_title_at: dict[str, str] = {}
    for session in sessions:
        seconds = session.active_seconds
        previous = totals.get(session.key)
        if previous is None:
            merged = ReadingBookStats(key=session.key, title=session.title)
        else:
            merged = previous
        if session.ended_at >= latest_title_at.get(session.key, ""):
            latest_title_at[session.key] = session.ended_at
            title = session.title or merged.title
            author = session.author or merged.author
        else:
            title = merged.title
            author = merged.author
        totals[session.key] = ReadingBookStats(
            key=session.key,
            title=title,
            author=author,
            seconds=merged.seconds + seconds,
            words=merged.words + session.words_read,
            sessions=merged.sessions + 1,
            furthest_word=max(merged.furthest_word, session.furthest_word),
            book_words=max(merged.book_words, session.book_words),
            finished=merged.finished or session.is_finished,
            last_read_at=max(merged.last_read_at, session.ended_at),
        )
    return totals


def reading_overview(
    sessions: Iterable[ReadingSession],
    *,
    today: date,
    goal_minutes: int = 0,
    tz=None,
) -> ReadingOverview:
    """Сводка для шапки страницы статистики."""
    session_list = list(sessions)
    daily = daily_reading_stats(session_list, tz=tz)
    books = book_reading_totals(session_list)
    today_stats = daily.get(today.isoformat(), DayReadingStats(date=today.isoformat()))
    return ReadingOverview(
        total_seconds=sum(day.seconds for day in daily.values()),
        total_words=sum(session.words_read for session in session_list),
        session_count=len(session_list),
        books_opened=len(books),
        books_finished=sum(1 for book in books.values() if book.finished),
        days_read=sum(1 for day in daily.values() if day.seconds > 0),
        streak=current_reading_streak(
            session_list, today=today, goal_minutes=goal_minutes, tz=tz
        ),
        today=today_stats,
    )
