"""Волна B: страница статистики чтения и запись сессии читалкой."""

from datetime import date, datetime, time, timedelta, timezone

from book_analyzer.core import ReadingSegment, ReadingSession

TODAY = date.today()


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


def _session(sid, book, title, segments, *, book_words=1000, chapters=3):
    return ReadingSession(
        id=sid,
        book_id=book,
        path=f"/books/{book}.txt",
        title=title,
        started_at=segments[0].started_at,
        ended_at=segments[-1].ended_at,
        book_words=book_words,
        chapter_count=chapters,
        segments=tuple(segments),
    )


def _seed_journal(main_window) -> None:
    yesterday = TODAY - timedelta(days=1)
    day_before = TODAY - timedelta(days=2)
    finished = _seg(TODAY, 0, 25, 2, 700, 990)
    today_more = _seg(TODAY, 30, 15, 2, 990, 1000)
    main_window._reading_store.append_session(
        _session("s-today", "bookA", "Альфа", [finished, today_more])
    )
    main_window._reading_store.append_session(
        _session("s-yesterday", "bookA", "Альфа", [_seg(yesterday, 0, 30, 1, 300, 600)])
    )
    main_window._reading_store.append_session(
        _session("s-before", "bookB", "Бета", [_seg(day_before, 0, 30, 0, 0, 200)])
    )


def test_reading_stats_page_summary_books_and_goal(main_window):
    _seed_journal(main_window)
    window = main_window.open_reading_stats()
    qtbot_add = window  # виджет уже в стеке главного окна фикстуры
    assert qtbot_add is window

    summary = window.summary_label.text()
    assert "Сегодня: 40 мин" in summary
    assert "серия: 3 дня" in summary  # сегодня/вчера/позавчера по 25+ мин при цели 20
    assert "книг закончено: 1 из 2" in summary

    assert window.books_table.rowCount() == 2
    assert window.books_table.item(0, 0).text() == "Альфа"
    assert window.books_table.item(0, 4).text() == "закончена"
    assert window.recent_list.count() == 3

    # Цель 45 мин: сегодня и вчера её не дотягивают — серия обнуляется, цель в конфиг.
    window.goal_spin.setValue(45)
    assert main_window._config.get("reading_goal_minutes") == 45
    assert "серия: 0 дней" in window.summary_label.text()


def test_reading_stats_empty_journal(main_window):
    window = main_window.open_reading_stats()
    assert "Журнал пуст" in window.summary_label.text()
    assert window.books_table.rowCount() == 0


BOOK_TEXT = (
    "Глава 1\n" + "первое слово второе слово " * 30 + "\n"
    # Длинная глава: иначе текст помещается на экране и доли прокрутки нет.
    "Глава 2\n" + "альфа бета гамма дельта эпсилон дзета " * 200 + "\n"
)


def test_reader_records_session_on_hide(main_window, tmp_path):
    book = tmp_path / "demo.txt"
    book.write_text(BOOK_TEXT, encoding="utf-8")
    assert main_window.load_book(book) is True
    reader = main_window.open_reader()
    assert reader is not None

    main_window.show()
    reader.show()
    reader.load_chapter(1, 0.5)
    bar = reader.text_area.verticalScrollBar()
    bar.setValue(bar.maximum())
    reader.hide()

    sessions = main_window._reading_store.list_sessions()
    assert len(sessions) == 1
    session = sessions[0]
    assert session.book_id
    assert session.chapter_count == 2
    last_segment = session.segments[-1]
    assert last_segment.chapter_index == 1
    assert last_segment.words_read > 0


def test_reader_session_carries_book_title_author_and_zone(qtbot, main_window, tmp_path):
    """#25: сессия пишется с названием/автором LoadedBook, а не именем файла,
    и локальным смещением зоны в отметках времени."""
    from epub_sample import make_epub_bytes, xhtml

    book = tmp_path / "file-name.epub"
    book.write_bytes(
        make_epub_bytes(
            {
                "ch1.xhtml": xhtml(
                    "<h1>Глава 1</h1><p>"
                    + "сигнал химик прибор ночь " * 300
                    + "</p>"
                )
            },
            title="Настоящее Название",
            author="Настоящий Автор",
        )
    )
    assert main_window.load_book(book) is True
    reader = main_window.open_reader()
    assert reader is not None
    qtbot.addWidget(reader)
    reader.show()
    reader.load_chapter(0, 0.5)
    # Немного «почитаем»: проматываем и ждём, чтобы сегмент не был пустым.
    bar = reader.text_area.verticalScrollBar()
    bar.setValue(bar.maximum())
    reader.hide()

    sessions = main_window._reading_store.list_sessions()
    assert len(sessions) == 1
    session = sessions[0]
    assert session.title == "Настоящее Название"  # не stem имени файла
    assert session.author == "Настоящий Автор"
    # Отметки несут смещение локальной зоны (+HH:MM в конце ISO).
    assert session.started_at[-6] in "+-" and session.started_at[-3] == ":"
    assert session.segments
    assert session.segments[0].started_at[-6] in "+-"


def _open_reader_near_end(main_window, tmp_path, chapter=1):
    """Книга открыта, читалка на главе chapter, прокручена до конца (слова есть)."""
    book = tmp_path / "demo.txt"
    book.write_text(BOOK_TEXT, encoding="utf-8")
    assert main_window.load_book(book) is True
    reader = main_window.open_reader()
    assert reader is not None
    main_window.show()
    reader.show()
    reader.load_chapter(chapter, 0.0)
    bar = reader.text_area.verticalScrollBar()
    bar.setValue(bar.maximum())
    return reader


def test_reader_idle_pause_excludes_long_pause(main_window, tmp_path):
    """Бета pause-aware: простой дольше тайм-аута не попадает в активное время."""
    from book_analyzer.core import READING_IDLE_TIMEOUT_SECONDS, parse_iso_datetime

    reader = _open_reader_near_end(main_window, tmp_path)
    # Симулируем: читали 5 минут, потом отошли на 10 минут.
    last_activity = reader._last_activity_at - timedelta(minutes=10)
    reader._segment_started_at = (last_activity - timedelta(minutes=5)).isoformat()
    reader._last_activity_at = last_activity

    reader._on_reading_idle_tick()
    assert reader._reading_paused
    assert reader._segment_chapter is None
    closed = reader._session_segments[-1]
    assert closed.chapter_index == 1
    expected_end = last_activity + timedelta(seconds=READING_IDLE_TIMEOUT_SECONDS)
    end_dt = parse_iso_datetime(closed.ended_at)
    assert abs((end_dt - expected_end).total_seconds()) < 1

    # Активность возобновляет сегмент с текущей позиции.
    reader._note_reading_activity()
    assert not reader._reading_paused
    assert reader._segment_chapter == 1
    # «Почитали» ещё 30 секунд после паузы (сегмент не пустой при закрытии).
    reader._segment_started_at = (reader._last_activity_at - timedelta(seconds=30)).isoformat()

    reader.hide()
    sessions = main_window._reading_store.list_sessions()
    assert len(sessions) == 1
    session = sessions[0]
    ch1 = [s for s in session.segments if s.chapter_index == 1]
    assert len(ch1) == 2  # до паузы и после
    gap = (
        parse_iso_datetime(ch1[1].started_at) - parse_iso_datetime(ch1[0].ended_at)
    ).total_seconds()
    assert gap > 60  # простой исключён из активного времени
    span = (
        parse_iso_datetime(ch1[-1].ended_at) - parse_iso_datetime(ch1[0].started_at)
    ).total_seconds()
    assert session.active_seconds < span - 60 + 2  # с допуском на округления


def test_reader_inactive_window_pauses(main_window, tmp_path):
    """Окно ушло в фон после активности — сегмент закрыт паузой при тике."""
    from book_analyzer.core import READING_IDLE_TIMEOUT_SECONDS, parse_iso_datetime

    reader = _open_reader_near_end(main_window, tmp_path)
    reader._window_was_active = True
    reader.isActiveWindow = lambda: False  # окно в фоне (instance-shadow)
    reader._on_reading_idle_tick()
    assert reader._reading_paused
    assert reader._segment_chapter is None
    closed = reader._session_segments[-1]
    end_dt = parse_iso_datetime(closed.ended_at)
    cap = reader._last_activity_at + timedelta(seconds=READING_IDLE_TIMEOUT_SECONDS)
    assert end_dt <= cap + timedelta(seconds=1)


def test_autoscroll_tick_counts_as_activity(main_window, tmp_path):
    """Автопрокрутка = чтение: тик снимает паузу и обновляет активность."""
    reader = _open_reader_near_end(main_window, tmp_path)
    reader._last_activity_at = reader._last_activity_at - timedelta(minutes=10)
    reader._on_reading_idle_tick()
    assert reader._reading_paused

    reader.isActiveWindow = lambda: True
    reader.autoscroll_button.setChecked(True)
    try:
        reader._on_autoscroll_tick()
        assert not reader._reading_paused
        assert reader._segment_chapter == 1
    finally:
        reader.autoscroll_button.setChecked(False)
