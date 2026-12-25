"""Читалка: навигация по главам, поиск, закладки."""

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
