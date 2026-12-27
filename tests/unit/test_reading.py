"""Волна B: журнал чтения — стор, сегменты, дневные агрегаты, серии, цели."""

import json
from datetime import date, datetime, time, timedelta, timezone

import pytest

from book_analyzer.core import (
    READING_IDLE_TIMEOUT_SECONDS,
    ReadingSegment,
    ReadingSession,
    book_reading_totals,
    current_reading_streak,
    daily_reading_stats,
    reading_overview,
    reading_pause_end,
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


def test_store_missing_version_read_as_current(tmp_path):
    # Hardening (бета): без поля version журнал читается как текущий формат.
    path = tmp_path / "reading_log.json"
    payload = {"sessions": [_session("s1", "b1", [_seg(TODAY, 0, 10, 0, 0, 50)]).to_dict()]}
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert [s.id for s in ReadingStore(path).list_sessions()] == ["s1"]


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


# --- #25: полуночи, строгий финиш, автор, компакция ---------------------------
def test_segment_split_at_local_midnight():
    zone = timezone(timedelta(hours=3))
    day = date(2026, 5, 20)
    start = datetime.combine(day, time(23, 0), tzinfo=zone)
    seg = ReadingSegment(
        chapter_index=0,
        started_at=start.isoformat(),
        ended_at=(start + timedelta(hours=2)).isoformat(),  # 23:00 -> 01:00
        word_from=0,
        word_to=100,
    )
    session = _session("night", "b1", [seg])
    daily = daily_reading_stats([session], tz=zone)
    assert set(daily) == {"2026-05-20", "2026-05-21"}
    assert daily["2026-05-20"].seconds == pytest.approx(3600)
    assert daily["2026-05-21"].seconds == pytest.approx(3600)
    assert daily["2026-05-20"].words + daily["2026-05-21"].words == 100
    assert daily["2026-05-20"].sessions == 1
    assert daily["2026-05-21"].sessions == 1  # сессия видна в обоих днях
    # Без tz день берётся из собственной зоны сегмента (смещение сохранено).
    daily_local = daily_reading_stats([session])
    assert set(daily_local) == {"2026-05-20", "2026-05-21"}


def test_finished_requires_monotonic_and_finale_time():
    # Телепорт в финал на 5 секунд — не финиш.
    teleported = _session("t", "b1", [_seg(TODAY, 0, 0.1, 2, 900, 990)])
    assert teleported.is_finished is False
    # Финал, затем откат в начало — не монотонно, не финиш.
    rolled_back = _session(
        "r",
        "b1",
        [
            _seg(TODAY, 0, 10, 2, 800, 990),
            _seg(TODAY, 20, 10, 0, 0, 100),
        ],
    )
    assert rolled_back.is_finished is False
    # Честное прохождение: монотонно, финал читается дольше порога.
    honest = _session(
        "h",
        "b1",
        [
            _seg(TODAY, 0, 20, 0, 0, 400),
            _seg(TODAY, 30, 20, 1, 400, 700),
            _seg(TODAY, 60, 5, 2, 700, 990),
        ],
    )
    assert honest.is_finished is True  # 5 мин в финале ≥ 30 c
    # Монотонно и долго в финале, но рубеж < 97% — не финиш.
    short = _session("s", "b1", [_seg(TODAY, 0, 40, 2, 700, 960)])
    assert short.is_finished is False


def test_session_author_roundtrip_and_totals():
    session = _session("a1", "b1", [_seg(TODAY, 0, 10, 0, 0, 100)], title="Книга")
    session = ReadingSession(
        id=session.id,
        book_id=session.book_id,
        path=session.path,
        title=session.title,
        started_at=session.started_at,
        ended_at=session.ended_at,
        book_words=session.book_words,
        chapter_count=session.chapter_count,
        segments=session.segments,
        author="Автор Книги",
    )
    restored = ReadingSession.from_dict(session.to_dict())
    assert restored.author == "Автор Книги"
    totals = book_reading_totals([session])
    assert totals["b1"].author == "Автор Книги"
    # Старые записи без author читаются с пустым значением.
    legacy = ReadingSession.from_dict({"id": "old", "title": "Старая"})
    assert legacy.author == ""


def test_store_compacts_old_sessions_and_caps_total(tmp_path):
    from book_analyzer import reading_store as store_module

    path = tmp_path / "reading_log.json"
    store = ReadingStore(path)
    old_day = date.today() - timedelta(days=store_module.COMPACT_AFTER_DAYS + 30)
    old_segments = [
        _seg(old_day, 0, 10, 0, 0, 100),
        _seg(old_day, 30, 10, 0, 100, 250),
        _seg(old_day, 60, 10, 1, 250, 400),
    ]
    old_session = _session("old1", "b1", old_segments)
    assert store.append_session(old_session)
    reloaded = ReadingStore(path)
    sessions = reloaded.list_sessions()
    assert len(sessions) == 1
    assert len(sessions[0].segments) == 1  # сегменты свёрнуты компакцией
    assert sessions[0].words_read == 400  # слова сохранены
    assert sessions[0].active_seconds == pytest.approx(30 * 60)  # длительность тоже

    # Потолок числа сессий: самые старые выбрасываются.
    original_cap = store_module.MAX_SESSIONS
    store_module.MAX_SESSIONS = 5
    try:
        capped = ReadingStore(tmp_path / "cap.json")
        for index in range(9):
            seg = _seg(TODAY - timedelta(days=index), 0, 10, 0, 0, 10)
            capped.append_session(_session(f"c{index}", "b1", [seg]))
        stored = capped.list_sessions()
        assert len(stored) == 5
        assert {s.id for s in stored} == {"c0", "c1", "c2", "c3", "c4"}  # новейшие
    finally:
        store_module.MAX_SESSIONS = original_cap


def test_reading_pause_end_caps_idle_tail():
    last = datetime(2026, 5, 20, 10, 0, tzinfo=timezone.utc)
    # Простой короче тайм-аута: закрываем «сейчас» (страница ещё читалась).
    soon = last + timedelta(seconds=30)
    assert reading_pause_end(last, soon) == soon
    # Простой длиннее тайм-аута: конец — last + тайм-аут, хвост не засчитываем.
    later = last + timedelta(minutes=30)
    assert reading_pause_end(last, later) == last + timedelta(
        seconds=READING_IDLE_TIMEOUT_SECONDS
    )
    # Кастомный тайм-аут.
    assert reading_pause_end(last, later, timeout_seconds=60) == last + timedelta(
        seconds=60
    )
