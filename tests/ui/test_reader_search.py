"""Глубокий поиск в читалке (C2): панель по главам, прыжок к месту, слово из аналитики."""

from PySide6.QtCore import Qt

from book_analyzer.core import BookSearchHit


def _open_reader(loaded_window):
    reader = loaded_window.open_reader()
    assert reader is not None
    return reader


def _hit_items(reader):
    return [
        reader.search_results_list.item(row)
        for row in range(reader.search_results_list.count())
        if isinstance(
            reader.search_results_list.item(row).data(Qt.ItemDataRole.UserRole),
            BookSearchHit,
        )
    ]


def test_global_search_groups_by_chapter_and_jumps(loaded_window):
    reader = _open_reader(loaded_window)
    reader.search_edit.setText("сигнал")
    hits = reader.run_global_search()

    # «Сигнал» в преамбуле + «Сигнала», «сигнал», «сигнал» в Главе 2 (подстрока).
    assert len(hits) == 4
    assert "4 совпадения" in reader.search_summary_label.text()
    assert "в 2 главах" in reader.search_summary_label.text()
    texts = [
        reader.search_results_list.item(row).text()
        for row in range(reader.search_results_list.count())
    ]
    headers = [t for t in texts if "совпад" in t]
    assert len(headers) == 2
    assert "Вступление" in headers[0] and "Глава 2" in headers[1]

    # Второе совпадение по книге — «Сигнала» в Главе 2: клик прыгает точно к нему.
    reader._on_search_result_clicked(_hit_items(reader)[1])
    assert reader.current_chapter_index == 2
    assert reader.text_area.textCursor().selectedText() == "Сигнал"  # подстрока в «Сигнала»


def test_global_search_whole_word_and_case_options(loaded_window):
    reader = _open_reader(loaded_window)
    reader.search_edit.setText("сигнал")

    reader.search_whole_word_box.setChecked(True)
    assert len(reader.run_global_search()) == 3  # «Сигнала» как слово не подходит

    reader.search_whole_word_box.setChecked(False)
    reader.search_case_box.setChecked(True)
    hits = reader.run_global_search()
    assert len(hits) == 2  # только строчные «сигнал» в Главе 2
    assert all(h.matched == "сигнал" for h in hits)


def test_apply_search_query_jumps_to_first_hit(loaded_window):
    reader = _open_reader(loaded_window)
    hits = reader.apply_search_query("сигнал", whole_word=True)
    assert len(hits) == 3
    assert reader.search_edit.text() == "сигнал"
    assert reader.current_chapter_index == 0  # первое совпадение — в преамбуле
    assert reader.text_area.textCursor().selectedText().casefold() == "сигнал"


def test_jump_to_hit_in_continuous_mode(loaded_window):
    reader = _open_reader(loaded_window)
    reader.continuous_mode_button.setChecked(True)
    hits = reader.apply_search_query("сигнал")
    chapter2_hit = next(h for h in hits if h.chapter_index == 2)
    assert reader.jump_to_search_hit(chapter2_hit) is True
    assert reader.text_area.textCursor().selectedText() == "Сигнал"  # подстрока в «Сигнала»


def test_analytics_word_double_click_opens_reader_search(qtbot, loaded_window):
    analytics = loaded_window.open_analytics()
    assert analytics is not None
    qtbot.addWidget(analytics)
    analytics.tabs.setCurrentIndex(1)
    first = analytics.words_table.item(0, 0)
    assert first is not None and first.text() == "сигнал"

    analytics.words_table.itemDoubleClicked.emit(first)

    reader = loaded_window._reader_window
    assert reader is not None
    assert reader.search_edit.text() == "сигнал"
    assert len(reader._search_hits) == 3  # поиск целиком словом, без регистра
    assert reader.text_area.textCursor().selectedText().casefold() == "сигнал"
