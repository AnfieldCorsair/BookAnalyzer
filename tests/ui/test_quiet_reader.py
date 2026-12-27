"""Фаза B «тихой читалки»: колонка, оглавление, лента, прогресс, фокус."""

from PySide6.QtCore import Qt
from sample_data import SAMPLE_TEXT


def open_sample_reader(loaded_window):
    reader = loaded_window.open_reader()
    assert reader is not None
    return reader


def test_text_column_centered_on_wide_reader(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.resize(1100, 750)
    qtbot.waitUntil(lambda: reader.text_area.document().textWidth() > 0)

    document = reader.text_area.document()
    assert 300 < document.textWidth() < 900  # мера ~68 знаков, не во всю ширину
    assert reader.text_area.viewportMargins().left() >= 40  # колонка по центру


def test_toc_drawer_hidden_by_default_and_hides_on_select(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    assert not reader.toc_pane.isVisible()
    assert not reader.toc_toggle_button.isChecked()

    reader.toc_toggle_button.click()
    assert reader.toc_pane.isVisible()

    reader.chapter_list.setCurrentRow(2)
    assert reader.current_chapter_index == 2
    assert not reader.toc_pane.isVisible()  # выбрали главу — панель уехала


def test_default_mode_is_per_chapter(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    assert reader.reading_mode == "chapters"
    reader.load_chapter(1)
    text = reader.text_area.toPlainText()
    assert "Химик" in text
    assert "Финал" not in text  # последняя глава не подмешана


def tall_book(chapters_lines=60):
    """Книга с длинными главами: лента реально прокручивается."""
    chunks = ["Преамбула.\n" + "Вводная строка.\n" * 10]
    for number in (1, 2, 3):
        body = "".join(f"Строка главы {number} номер {i}.\n" for i in range(chapters_lines))
        chunks.append(f"Глава {number}\n{body}")
    chunks.append("Финал.\n" + "Финальная строка.\n" * 10)
    return "".join(chunks)


def test_continuous_mode_shows_all_chapters_and_tracks_position(
    qtbot, loaded_window, config
):
    loaded_window.load_text(tall_book(), "books/demo.txt")
    reader = open_sample_reader(loaded_window)
    reader.continuous_mode_button.click()
    qtbot.waitUntil(lambda: reader.text_area.verticalScrollBar().maximum() > 0)

    assert reader.reading_mode == "continuous"
    assert config.get("reading_mode") == "continuous"
    # Ленивая лента: заголовки всех глав в документе сразу, тела — по мере
    # чтения (финальная глава подгрузится прыжком/скроллом ниже).
    text = reader.text_area.toPlainText()
    assert "Глава 1" in text and "Глава 3" in text

    reader.load_chapter(3)
    assert "Финал" in reader.text_area.toPlainText()
    assert reader.current_chapter_index == 3
    qtbot.waitUntil(lambda: reader._chapter_at_top() == 3)

    # Прокрутка ленты от начала доводит текущую главу до последней.
    bar = reader.text_area.verticalScrollBar()
    bar.setValue(bar.maximum())
    qtbot.waitUntil(lambda: reader.current_chapter_index == 3)

    reader.continuous_mode_button.click()  # обратно в режим глав
    assert reader.reading_mode == "chapters"
    assert "Финал" in reader.text_area.toPlainText()  # глава 3 = последняя


def test_continuous_bookmark_roundtrip(qtbot, loaded_window, config):
    loaded_window.load_text(tall_book(), "books/demo.txt")
    reader = open_sample_reader(loaded_window)
    reader.continuous_mode_button.click()
    reader.load_chapter(2)
    assert reader.save_bookmark() is True

    resumed = loaded_window.open_bookmark()
    assert resumed is not None
    assert resumed.reading_mode == "continuous"
    assert resumed.current_chapter_index == 2
    assert SAMPLE_TEXT  # sanity фикстуры


def test_progress_and_remaining_time(qtbot, loaded_window):
    # 600 слов: на старте ≈3 мин, в последней главе — заметно меньше.
    big_text = (
        "Глава 1\n" + "слово " * 300 + "\nГлава 2\n" + "слово " * 300 + "\n"
    )
    loaded_window.load_text(big_text, "books/demo.txt")
    reader = open_sample_reader(loaded_window)
    assert reader.progress_bar.weights and len(reader.progress_bar.weights) == 2
    assert reader.overall_progress() == 0.0
    at_start = reader.remaining_reading_minutes()
    assert at_start >= 3
    assert "Осталось" in reader.remaining_time_label.text()

    reader.load_chapter(1)
    assert reader.overall_progress() > 0.4
    assert reader.remaining_reading_minutes() < at_start


def test_focus_mode_hides_chrome_and_esc_restores(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.focus_mode_button.click()
    assert reader.focus_mode
    assert not reader.toolbar_widget.isVisible()
    assert not reader.nav_widget.isVisible()
    assert not reader.progress_widget.isVisible()

    qtbot.keyPress(reader.text_area, Qt.Key.Key_Escape)
    assert not reader.focus_mode
    assert reader.toolbar_widget.isVisible()


def test_back_button_returns_home_and_saves_bookmark(qtbot, loaded_window, config):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(2)
    assert loaded_window.on_home_page is False

    reader.back_button.click()

    assert loaded_window.on_home_page is True
    bookmark = config.get_bookmark("books/demo.txt")
    assert bookmark is not None
    assert bookmark["chapter"] == 2  # hideEvent сохранил позицию сам


def test_per_book_typography_overrides_global(qtbot, loaded_window, config):
    reader = open_sample_reader(loaded_window)
    reader.typography_size_slider.setValue(24)
    reader._flush_pending_settings()  # дебаунс сохранения типографики (P0-7)
    assert config.get_book_typography("books/demo.txt") == {
        "font_family": reader.typography_font_combo.currentText(),
        "font_size": 24,
        "line_spacing": reader.typography_line_spacing_spin.value(),
    }

    config.set("font_size", 10)  # глобальный дефолт теперь другой
    resumed = loaded_window.open_reader()
    assert resumed is not None
    assert resumed.typography_size_spin.value() == 24  # per-book важнее
    assert resumed.text_area.font().pointSize() == 24


def test_progress_bar_groups_many_chapters(qtbot):
    # rc1-fix-5 (perf #9): у книги >200 глав сегментов ≤50 (группы),
    # клик по сегменту ведёт в первую главу группы; у короткой книги
    # сегменты — по главам, как раньше.
    from book_analyzer.ui.reader_window import ChapterProgressBar

    bar = ChapterProgressBar()
    qtbot.addWidget(bar)
    bar.resize(600, 14)
    bar.set_progress([10.0] * 400, current=250, fraction=0.5)
    assert bar.weights and len(bar.weights) == 400  # веса — по главам
    assert len(bar._segment_bounds()) == len(bar.groups) <= 50
    assert bar.groups[bar._current_group()][0] <= 250 <= bar.groups[bar._current_group()][1]

    bar.set_progress([10.0] * 3, current=1, fraction=0.5)
    assert bar.groups == [(0, 0), (1, 1), (2, 2)]
    assert bar._current_group() == 1
