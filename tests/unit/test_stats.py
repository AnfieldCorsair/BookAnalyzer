"""Базовая статистика — паритет с главным окном legacy."""

from book_analyzer.core import basic_stats, format_int, format_reading_time


def test_basic_stats_counts():
    text = "один два  три\nчетыре"
    stats = basic_stats(text)
    assert stats.chars == len(text)
    assert stats.words == 4  # split() схлопывает двойные пробелы
    assert stats.pages_a4 == 1
    assert stats.pages_a5 == 1
    assert stats.reading_minutes == 1  # ceil(4 / 200)


def test_basic_stats_empty_text_is_zero():
    stats = basic_stats("")
    assert (stats.chars, stats.words, stats.pages_a4, stats.pages_a5) == (0, 0, 0, 0)
    assert stats.reading_minutes == 0


def test_pages_and_minutes_round_up():
    text = " ".join(["слово"] * 201)  # 201 слово → 2 минуты при 200 сл/мин
    stats = basic_stats(text)
    assert stats.words == 201
    assert stats.reading_minutes == 2
    assert stats.pages_a4 == 1  # 1205 символов < 1800


def test_format_reading_time():
    assert format_reading_time(0) == "0 мин"
    assert format_reading_time(59) == "59 мин"
    assert format_reading_time(60) == "1 ч 0 мин"
    assert format_reading_time(125) == "2 ч 5 мин"


def test_format_int_uses_spaces():
    assert format_int(0) == "0"
    assert format_int(999) == "999"
    assert format_int(1234567) == "1 234 567"
