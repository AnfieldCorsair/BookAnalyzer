"""Редактирование (пост-бета): фильтры вставки, сборка глав, копии-«ветки»."""

from book_analyzer.core import (
    PasteFilters,
    apply_paste_filters,
    insert_chapter_block,
    labeled_copy_name,
    normalize_dashes,
    normalize_quotes,
    sanitize_branch_label,
    unique_copy_path,
    write_book_text,
)


def test_normalize_quotes_basic_and_nested():
    assert normalize_quotes('"привет"') == "«привет»"
    assert (
        normalize_quotes('"внешние "внутренние" снова"')
        == "«внешние „внутренние“ снова»"
    )
    assert (
        normalize_quotes('Он сказал: "Иди сюда", — и вышел.')
        == "Он сказал: «Иди сюда», — и вышел."
    )


def test_normalize_quotes_apostrophes_and_mixed():
    assert normalize_quotes("don't do 'it'") == "don’t do ‘it’"
    assert normalize_quotes('Уже «типографские» и "прямые"') == "Уже «типографские» и «прямые»"
    assert normalize_quotes('"незакрытая') == "«незакрытая"  # без пары — лучшая попытка


def test_normalize_dashes():
    assert normalize_dashes("- Реплика\nслово - слово и 10-15, кое-что... -- тире") == (
        "— Реплика\nслово — слово и 10-15, кое-что… — тире"
    )


def test_apply_paste_filters_all_on():
    raw = 'сло-\nво "тест"  \r\n\r\n\r\n\r\nконец...'
    assert apply_paste_filters(raw, PasteFilters()) == "слово «тест»\n\nконец…"


def test_apply_paste_filters_selective():
    raw = 'сло-\nво "тест"  \n\n\n\nконец...'
    no_quotes = PasteFilters(normalize_quotes=False)
    # Кавычки не трогаем, но тире-фильтр ещё включён: «...» → «…».
    assert apply_paste_filters(raw, no_quotes) == 'слово "тест"\n\nконец…'
    nothing = PasteFilters(
        join_hyphen_breaks=False,
        collapse_blank_lines=False,
        trim_line_ends=False,
        normalize_quotes=False,
        normalize_dashes=False,
    )
    # Только нормализация CRLF выполняется всегда.
    assert apply_paste_filters("а\r\nб", nothing) == "а\nб"


def test_hyphen_join_compound_word_keeps_hyphen():
    assert apply_paste_filters("по-\nРусски", PasteFilters()) == "по-Русски"


def test_insert_chapter_block_middle_and_edges():
    text, pos = insert_chapter_block("начало\nконец", 7, "Глава 9", "тело")
    assert text == "начало\n\nГлава 9\n\nтело\n\nконец"
    assert text[pos:] == "конец"
    start, pos_start = insert_chapter_block("текст", 0, "Глава 1", "тело")
    assert start == "Глава 1\n\nтело\n\nтекст"
    assert start[pos_start:] == "текст"
    empty_body, _ = insert_chapter_block("текст", 5, "Глава 2", "")
    assert empty_body == "текст\n\nГлава 2"


def test_sanitize_and_copy_naming():
    assert sanitize_branch_label("  ветка: правки/1  ") == "ветка- правки-1"
    assert sanitize_branch_label("   ") == ""
    assert labeled_copy_name("книга", "правка 1") == "книга — правка 1"
    assert labeled_copy_name("книга", "") == "книга"


def test_unique_copy_path_avoids_collisions(tmp_path):
    source = tmp_path / "книга.txt"
    source.write_text("оригинал", encoding="utf-8")
    first = unique_copy_path(source, "правка 1")
    assert first.name == "книга — правка 1.txt"
    first.write_text("x", encoding="utf-8")
    second = unique_copy_path(source, "правка 1")
    assert second.name == "книга — правка 1 (2).txt"


def test_write_book_text_roundtrip_utf8(tmp_path):
    target = tmp_path / "книга.txt"
    write_book_text(target, "текст — «кавычки»")
    assert target.read_text(encoding="utf-8") == "текст — «кавычки»"
    assert not (tmp_path / "книга.txt.tmp").exists()
