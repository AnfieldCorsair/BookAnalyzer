"""Волна B: журнал чтения — стор, сегменты, дневные агрегаты, серии, цели."""

from datetime import date, datetime, time, timedelta, timezone

import pytest

from book_analyzer.core import (
    ReadingSegment,
    ReadingSession,
    book_reading_totals,
    current_reading_streak,
    daily_reading_stats,
    reading_overview,
    reading_series,
)
from book_analyzer.reading_store import ReadingStore

TODAY = date(2026, 5, 20)


def _iso(day: date, hour: int = 10, minute: int = 0) -> str:
    return datetime.combine(day, time(hour, minute), tzinfo=timezone.utc).isoformat()


def _seg(day: date, start_min: int, dur_min: int, chapter: int, w_from: int, w_to: int):
    start = datetime.combine(day, time(10, 0), tzinfo=timezone.utc) + timedelta(
        minutes=start_min
    )
    return ReadingSegment(
        chapter_index=chapter,
        started_at=start.isoformat(),
        ended_at=(start + timedelta(minutes=dur_min)).isoformat(),
        word_from=w_from,
        word_to=w_to,
    )


def _session(sid: str, book: str, segments, *, book_words=1000, chapters=3, title="Книга"):
    return ReadingSession(
        id=sid,
        book_id=book,
        path=f"/books/{book}.txt",
        title=title,
        started_at=segments[0].started_at if segments else _iso(TODAY),
        ended_at=segments[-1].ended_at if segments else _iso(TODAY),
        book_words=book_words,
        chapter_count=chapters,
        segments=tuple(segments),
    )


def test_store_roundtrip_and_dedup(tmp_path):
    path = tmp_path / "reading_log.json"
    store = ReadingStore(path)
    session = _session("s1", "b1", [_seg(TODAY, 0, 30, 0, 0, 300)])
    assert store.append_session(session)
    assert store.append_session(session)  # дубль по id не плодим
    reloaded = ReadingStore(path)
    sessions = reloaded.list_sessions()
    assert len(sessions) == 1
    assert sessions[0].to_dict() == session.to_dict()
    assert sessions[0].words_read == 300
    assert sessions[0].active_seconds == pytest.approx(1800)


def test_store_tolerant_corrupt_and_version(tmp_path):
    path = tmp_path / "reading_log.json"
    path.write_text("{битый json", encoding="utf-8")
    store = ReadingStore(path)
    assert store.list_sessions() == []
    session = _session("s1", "b1", [_seg(TODAY, 0, 10, 0, 0, 50)])
    assert store.append_session(session)
    backup = path.with_name("reading_log.json.bak")
    assert backup.exists() and "битый" in backup.read_text(encoding="utf-8")
    assert ReadingStore(path).list_sessions()[0].id == "s1"

    path.write_text('{"version": 99, "sessions": []}', encoding="utf-8")
    assert ReadingStore(path).list_sessions() == []


def test_daily_stats_split_at_midnight_and_series():
    y = TODAY - timedelta(days=1)
    late = ReadingSegment(
        chapter_index=0,
        started_at=_iso(y, 23, 50),
        ended_at=_iso(y, 23, 59),
        word_from=0,
        word_to=90,
    )
    early = ReadingSegment(
        chapter_index=0,
        started_at=_iso(TODAY, 0, 1),
        ended_at=_iso(TODAY, 0, 11),
        word_from=90,
        word_to=190,
    )
    session = _session("night", "b1", [late, early])
    daily = daily_reading_stats([session], tz=timezone.utc)
    assert daily[y.isoformat()].minutes == pytest.approx(9)
    assert daily[TODAY.isoformat()].words == 100
    assert daily[TODAY.isoformat()].sessions == 1

    series = reading_series([session], today=TODAY, days=30, tz=timezone.utc)
    assert len(series) == 30 and series[-1].date == TODAY.isoformat()
    assert series[-2].words == 90
    assert sum(d.words for d in series) == 190


def _reading_on(days_minutes: list[tuple[int, int]], book: str = "b1") -> list[ReadingSession]:
    """Сессии: (сколько дней назад, минут) — каждая отдельной сессией в полдень."""
    sessions = []
    for index, (ago, minutes) in enumerate(days_minutes):
        day = TODAY - timedelta(days=ago)
        seg = _seg(day, 0, minutes, 0, 0, minutes * 10)
        sessions.append(_session(f"s{index}", book, [seg]))
    return sessions


def test_streak_with_goal_and_grace():
    # сегодня 10 мин при цели 20 — серия ещё жива со вчера (grace), рвётся на пустом дне
    sessions = _reading_on([(0, 10), (1, 30), (2, 25), (4, 60)])
    assert current_reading_streak(sessions, today=TODAY, goal_minutes=20, tz=timezone.utc) == 2
    # без цели сегодняшний день тоже считается
    assert current_reading_streak(sessions, today=TODAY, goal_minutes=0, tz=timezone.utc) == 3
    # вчера и сегодня пусто — серия ноль
    empty_recent = _reading_on([(3, 60), (4, 60)])
    assert current_reading_streak(empty_recent, today=TODAY, goal_minutes=0, tz=timezone.utc) == 0


def test_book_totals_finished_and_overview():
    finished_seg = _seg(TODAY, 0, 20, 2, 800, 990)  # последняя глава, 99% книги
    progress_seg = _seg(TODAY, 30, 15, 0, 0, 120)
    sessions = [
        _session("a", "bookA", [finished_seg], title="Альфа"),
        _session("b", "bookA", [_seg(TODAY, 60, 10, 0, 0, 50)], title="Альфа"),
        _session("c", "bookB", [progress_seg], title="Бета"),
    ]
    totals = book_reading_totals(sessions)
    assert totals["bookA"].finished is True
    assert totals["bookA"].sessions == 2
    assert totals["bookA"].words == 240
    assert totals["bookB"].finished is False
    assert totals["bookB"].progress_fraction == pytest.approx(0.12)

    overview = reading_overview(sessions, today=TODAY, goal_minutes=20, tz=timezone.utc)
    assert overview.session_count == 3
    assert overview.books_opened == 2 and overview.books_finished == 1
    assert overview.total_words == 360
    assert overview.today.minutes == pytest.approx(45)
    assert overview.days_read == 1 and overview.streak == 1


def test_session_from_dict_tolerant():
    session = ReadingSession.from_dict(
        {
            "id": "x",
            "book_words": "много",
            "segments": [{"chapter_index": 1, "word_from": 5, "word_to": 9}, "мусор"],
        }
    )
    assert session.book_words == 0
    assert len(session.segments) == 1 and session.segments[0].words_read == 4
    with pytest.raises(TypeError):
        ReadingSession.from_dict("не словарь")  # type: ignore[arg-type]
