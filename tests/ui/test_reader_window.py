"""Читалка: навигация по главам, поиск, закладки."""

import pytest
from sample_data import SAMPLE_TEXT


def open_sample_reader(loaded_window):
    reader = loaded_window.open_reader()
    assert reader is not None
    return reader


def test_opens_at_first_chapter(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    qtbot.addWidget(reader)
    # Преамбула + 3 главы.
    assert [c.title for c in reader.chapters] == [
        "Вступление / Без названия",
        "Глава 1",
        "Глава 2",
        "Глава 3",
    ]
    assert reader.current_chapter_index == 0
    assert reader.chapter_info_label.text() == "Глава 1 из 4"
    assert not reader.prev_button.isEnabled()
    assert reader.next_button.isEnabled()


def test_next_prev_and_toc(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    qtbot.addWidget(reader)

    reader.next_button.click()
    assert reader.current_chapter_index == 1
    assert "Химик" in reader.text_area.toPlainText()

    reader.prev_chapter()
    assert reader.current_chapter_index == 0

    reader.chapter_list.setCurrentRow(3)
    assert reader.current_chapter_index == 3
    assert reader.chapter_info_label.text() == "Глава 4 из 4"
    assert not reader.next_button.isEnabled()


def test_out_of_range_chapter_falls_back_to_first(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    qtbot.addWidget(reader)
    reader.load_chapter(99)
    assert reader.current_chapter_index == 0


def test_search_in_chapter_highlights_all_matches(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    qtbot.addWidget(reader)
    reader.load_chapter(2)  # «Глава 2»: сигнал ×3 подстрочно (Сигнала/сигнал×2)
    reader.search_edit.setText("сигнал")
    count = reader.search_in_chapter()
    assert count == 3
    assert len(reader.text_area.extraSelections()) == 3


def test_search_global_finds_chapter_titles(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    qtbot.addWidget(reader)
    # «Химика» есть и в преамбуле — поиск по телам всех глав её включает.
    assert reader.find_chapters("химик") == [
        "Вступление / Без названия",
        "Глава 1",
        "Глава 2",
    ]
    assert reader.find_chapters("отсутствует") == []


def test_bookmark_roundtrip_through_config(qtbot, loaded_window, config):
    reader = open_sample_reader(loaded_window)
    qtbot.addWidget(reader)
    reader.load_chapter(2)
    assert reader.save_bookmark() is True

    bookmark = config.get_bookmark("books/demo.txt")
    assert bookmark is not None
    assert bookmark["chapter"] == 2

    resumed = loaded_window.open_bookmark()
    assert resumed is not None
    assert resumed.current_chapter_index == 2
    assert "Глава 3 из 4" == resumed.chapter_info_label.text()


def test_reader_uses_configured_font_size(config, loaded_window):
    config.set("font_size", 22)
    reader = loaded_window.open_reader()
    assert reader.text_area.font().pointSize() == 22
    assert SAMPLE_TEXT  # текст фикстуры непуст — sanity


def test_toc_groups_micro_chapters(qtbot, main_window):
    # 251 глава: оглавление сворачивается в группы (≤50 строк), навигация
    # по строкам и синхронизация текущей строки работают через группы.
    text = "".join(f"Глава {i}\nТекст главы {i}.\n" for i in range(1, 252))
    main_window.load_text(text, "books/many.txt")
    reader = open_sample_reader(main_window)
    qtbot.addWidget(reader)

    assert len(reader.chapters) == 251
    assert reader.chapter_list.count() <= 50
    assert reader.chapter_list.count() < len(reader.chapters)

    reader.load_chapter(120)
    row = reader.chapter_list.currentRow()
    first, last = reader._toc_groups[row]
    assert first <= 120 <= last

    reader.chapter_list.setCurrentRow(0)
    assert reader.current_chapter_index == 0


def test_copy_chapter_to_clipboard(qtbot, loaded_window):
    """«Копировать главу»: заголовок + тело текущей главы в буфере обмена."""
    from PySide6.QtGui import QGuiApplication

    reader = loaded_window.open_reader()
    assert reader is not None
    qtbot.addWidget(reader)
    reader.show()
    reader.load_chapter(1)

    reader._copy_chapter_to_clipboard()

    chapter = reader.chapters[1]
    expected = f"{chapter.title}\n\n{chapter.content}"
    if chapter.content.casefold().startswith(chapter.title.casefold()):
        expected = chapter.content
    assert QGuiApplication.clipboard().text() == expected
    assert chapter.content[:40] in QGuiApplication.clipboard().text()


def test_copy_selection_to_clipboard(qtbot, loaded_window):
    """«Копировать» по выделению: фрагмент уходит в буфер как обычный текст."""
    from PySide6.QtGui import QGuiApplication, QTextCursor

    reader = loaded_window.open_reader()
    assert reader is not None
    qtbot.addWidget(reader)
    reader.show()
    reader.load_chapter(0)

    plain = reader.text_area.toPlainText()
    position = plain.index("Химик")
    cursor = reader.text_area.textCursor()
    cursor.setPosition(position)
    cursor.setPosition(position + len("Химик"), QTextCursor.MoveMode.KeepAnchor)
    reader.text_area.setTextCursor(cursor)

    reader._copy_selection_to_clipboard()
    assert QGuiApplication.clipboard().text() == "Химик"


def test_save_bookmark_reports_config_error(loaded_window, monkeypatch):
    # rc1-fix-1: отказ записи закладки виден пользователю, а не глотается.
    reader = loaded_window.open_reader()
    assert reader is not None
    config = loaded_window._config

    def failing_save():
        config.last_save_error = "disk full"
        return False

    monkeypatch.setattr(config, "save_config", failing_save)
    try:
        assert reader.save_bookmark() is True
        assert "Закладка не сохранена" in loaded_window.statusBar().currentMessage()
    finally:
        config.last_save_error = None  # иначе closeEvent окна спросит при teardown


def test_typography_sliders_do_not_write_config_per_tick(qtbot, loaded_window, monkeypatch):
    # P0-7: серия тиков слайдеров не пишет конфиг; один flush — одна запись
    # set_many + per-book, интервал применён.
    reader = open_sample_reader(loaded_window)
    qtbot.addWidget(reader)
    config = loaded_window._config

    writes = []
    real_set_many = config.set_many

    def counting_set_many(values):
        writes.append(dict(values))
        return real_set_many(values)

    monkeypatch.setattr(config, "set_many", counting_set_many)

    for size in (18, 22, 26, 20):
        reader.typography_size_slider.setValue(size)
    for spacing in (130, 150, 140):
        reader.typography_line_spacing_slider.setValue(spacing)

    assert writes == []  # ни одного тика — ни одной записи
    assert reader.text_area.font().pointSize() == 20  # рендер живой

    reader._flush_pending_settings()
    assert len(writes) == 1
    assert writes[0] == {
        "font_family": reader.typography_font_combo.currentText(),
        "font_size": 20,
        "line_spacing": 140,
    }
    assert config.get_book_typography("books/demo.txt")["font_size"] == 20
    document = reader.text_area.document()
    assert document.firstBlock().blockFormat().lineHeight() == pytest.approx(140.0)


def test_chapter_at_block_uses_bisect_semantics(qtbot, loaded_window):
    # rc1-fix-5 (perf #9): bisect по _heading_blocks равен прежнему
    # линейному проходу на всех позициях, включая до первого заголовка.
    reader = open_sample_reader(loaded_window)
    qtbot.addWidget(reader)
    reader._heading_blocks = [10, 25, 25, 60, 100]

    def linear(block_number):
        current = 0
        for index, heading in enumerate(reader._heading_blocks):
            if heading <= block_number:
                current = index
            else:
                break
        return current

    for block in range(130):
        assert reader._chapter_at_block(block) == linear(block)


def test_effective_chapter_index_uses_id_dict(qtbot, loaded_window):
    # rc1-fix-5 (perf #10): индекс по chapter_id — словарь, первое
    # вхождение при дублях, fallback на сохранённый индекс без id.
    from book_analyzer.core.annotations import Annotation

    reader = open_sample_reader(loaded_window)
    qtbot.addWidget(reader)
    ids = reader._chapter_ids
    assert reader._chapter_id_to_index[ids[0]] == 0
    probe = Annotation(
        book_path="books/demo.txt",
        chapter_index=99,
        chapter_id=ids[0],
        quote="цитата",
    )
    assert reader._effective_chapter_index(probe) == 0
    unknown = Annotation(
        book_path="books/demo.txt", chapter_index=2, chapter_id="нет-такого", quote="ц"
    )
    assert reader._effective_chapter_index(unknown) == 2
