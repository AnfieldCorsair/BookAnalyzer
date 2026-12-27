"""Разбиение на главы и поиск — паритет с двумя legacy-копиями парсера."""

from book_analyzer.core import (
    Chapter,
    chapters_containing,
    clamp_chapter_index,
    find_occurrences,
    split_chapters,
)

TEXT = "Преамбула автора\nГлава 1\nТекст один\nглава 2.1\nТекст два\n"


def test_split_with_intro_and_numbered_chapters():
    chapters = split_chapters(TEXT)
    assert chapters == [
        Chapter("Вступление", "Преамбула автора", chapter_id="txt:вступление#0"),
        Chapter("Глава 1", "Текст один", chapter_id="txt:глава 1#0"),
        Chapter("глава 2.1", "Текст два", chapter_id="txt:глава 2.1#0"),
    ]


def test_split_starting_directly_with_chapter_has_no_intro():
    chapters = split_chapters("Глава 1\nНачало сразу\n")
    assert chapters == [Chapter("Глава 1", "Начало сразу", chapter_id="txt:глава 1#0")]


def test_split_without_chapters_keeps_intro_chapter():
    # Legacy: текст без заголовков глав целиком уходит во вводную главу;
    # fallback «Весь текст» срабатывает только для пустого текста (ниже).
    assert split_chapters("Просто текст\nвторая строка") == [
        Chapter("Вступление", "Просто текст\nвторая строка", chapter_id="txt:вступление#0")
    ]
    reader = split_chapters(
        "Просто текст",
        intro_title="Вступление / Без названия",
        empty_title="Весь текст / Без глав",
    )
    assert reader == [
        Chapter(
            "Вступление / Без названия",
            "Просто текст",
            chapter_id="txt:вступление / без названия#0",
        )
    ]


def test_split_reader_intro_title_variant():
    chapters = split_chapters(TEXT, intro_title="Вступление / Без названия")
    assert chapters[0].title == "Вступление / Без названия"


def test_split_is_case_insensitive_and_uses_custom_keyword():
    chapters = split_chapters("CHAPTER 3\nBody\nChapter 4\nMore", keyword="chapter")
    assert [c.title for c in chapters] == ["CHAPTER 3", "Chapter 4"]


def test_heading_without_number_is_not_a_chapter():
    # «Глава о главном» — не заголовок (нет номера ни цифрой, ни словом);
    # «Глава первая» с числительным — заголовок (см. тест ниже про слова).
    chapters = split_chapters("Глава о главном\nТекст\nГлава 2\nДальше")
    assert chapters[0] == Chapter(
        "Вступление", "Глава о главном\nТекст", chapter_id="txt:вступление#0"
    )
    assert chapters[1].title == "Глава 2"


def test_blank_lines_before_first_heading_create_no_intro():
    # Регрессия cleanup: legacy создавал пустую вводную главу из-за
    # одних пустых строк перед первым заголовком.
    chapters = split_chapters("\n\nГлава 1\nТекст")
    assert chapters == [Chapter("Глава 1", "Текст", chapter_id="txt:глава 1#0")]


def test_trailing_heading_without_body_is_kept():
    # Регрессия cleanup: последний заголовок без тела терялся,
    # хотя пустые главы посреди текста сохранялись.
    chapters = split_chapters("Глава 1\nТекст\nГлава 2")
    assert chapters == [
        Chapter("Глава 1", "Текст", chapter_id="txt:глава 1#0"),
        Chapter("Глава 2", "", chapter_id="txt:глава 2#0"),
    ]


def test_empty_text():
    assert split_chapters("") == [Chapter("Весь текст", "", chapter_id="txt:весь текст#0")]


def test_clamp_chapter_index():
    chapters = split_chapters(TEXT)
    assert clamp_chapter_index(1, chapters) == 1
    assert clamp_chapter_index(-1, chapters) == 0
    assert clamp_chapter_index(99, chapters) == 0


def test_find_occurrences_is_case_insensitive_substring():
    # Legacy Tk-поиск: nocase + подстрока, поэтому «ДОМИК» тоже совпадает.
    assert find_occurrences("Дом дом ДОМИК", "дом") == [(0, 3), (4, 7), (8, 11)]
    assert find_occurrences("abc", "") == []
    assert find_occurrences("abc", "xyz") == []


def test_chapters_containing_searches_bodies_only():
    chapters = [
        Chapter("Глава 1", "текст про дом"),
        Chapter("дом в заголовке", "пусто"),
    ]
    assert chapters_containing(chapters, "ДОМ") == ["Глава 1"]
    assert chapters_containing(chapters, "") == []


def test_split_word_numeral_chapters():
    text = "Глава первая\nРаз\nГлава вторая\nДва\nЧасть третья\nТри\n"
    chapters = split_chapters(text, "глава, часть")
    assert [c.title for c in chapters] == ["Глава первая", "Глава вторая", "Часть третья"]
    assert chapters[1].content == "Два"


def test_split_english_and_roman_numerals():
    text = "Chapter One\nFirst\nChapter IV\nFourth\nChapter 5\nFifth\n"
    chapters = split_chapters(text, "chapter")
    assert [c.title for c in chapters] == ["Chapter One", "Chapter IV", "Chapter 5"]


def test_split_multiple_keywords_semicolon_and_default_fallback():
    text = "Книга 1\nРаз\nГлава 2\nДва\n"
    chapters = split_chapters(text, "книга; глава")
    assert [c.title for c in chapters] == ["Книга 1", "Глава 2"]
    # Пустой список ключевых слов откатывается к «глава».
    assert split_chapters("Глава 1\nТекст\n", "")[0].title == "Глава 1"
    # Прозаическая строка «Глава первая была…» — тоже граница (как и цифры раньше).
    assert len(split_chapters("Глава первая была долгой\nТекст\n")) == 1


def test_txt_chapter_ids_are_stable_and_disambiguate_duplicates():
    first = split_chapters(TEXT)
    # Смена keyword с сохранением тех же заголовков id не двигает.
    assert [c.chapter_id for c in split_chapters(TEXT, "глава, часть")] == [
        c.chapter_id for c in first
    ]
    # Одинаковые заголовки различаются порядковым номером.
    dup = split_chapters("Глава 1\nРаз\nГлава 1\nДва\n")
    assert [c.chapter_id for c in dup] == ["txt:глава 1#0", "txt:глава 1#1"]
    # Нормализация: регистр и лишние пробелы заголовку не помеха.
    spaced = split_chapters("  ГЛАВА   1  \nТекст\n")
    assert spaced[0].chapter_id == "txt:глава 1#0"


# --- #19: режимы оглавления и список ключевых слов ----------------------------


def test_split_chapters_markers_mode_only_full_marker_lines():
    text = "Пролог\nГлава 1\nТело.\nГлава 2 это абзац прозы, а не заголовок.\nТело.\n"
    chapters = split_chapters(text, mode="markers")
    assert [c.title for c in chapters] == ["Вступление", "Глава 1"]
    # Авто-режим тот же текст режет и по строке-префиксу.
    auto = split_chapters(text)
    assert [c.title for c in auto][-1].startswith("Глава 2")


def test_split_chapters_blank_mode():
    text = (
        "Вводный текст.\n\n"
        "Отъезд героя\n\n"
        "Он ушёл рано утром.\n\n"
        "Возвращение\n\n"
        "Он вернулся вечером.\n"
    )
    chapters = split_chapters(text, mode="blank")
    assert [c.title for c in chapters] == [
        "Вступление",
        "Отъезд героя",
        "Возвращение",
    ]


def test_split_chapters_regex_mode_and_broken_pattern_fallback():
    text = "Текст\n== Часть 1 ==\nТело\n== Часть 2 ==\nТело\n"
    chapters = split_chapters(text, mode="regex", pattern=r"^==\s*Часть")
    assert [c.title for c in chapters] == [
        "Вступление",
        "== Часть 1 ==",
        "== Часть 2 ==",
    ]
    # Битый шаблон откатывается в авто-эвристику, а не роняет разбиение.
    fallback = split_chapters("Глава 1\nТело\n", mode="regex", pattern="([")
    assert [c.title for c in fallback] == ["Глава 1"]


def test_split_chapters_keyword_as_list():
    text = "Глава 1\nТело\nЧасть 2\nТело\n"
    chapters = split_chapters(text, ["глава", "часть"])
    assert [c.title for c in chapters] == ["Глава 1", "Часть 2"]
