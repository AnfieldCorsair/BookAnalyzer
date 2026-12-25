"""Главное окно: статистика, кнопка закладки, переход в настройки."""

from sample_data import SAMPLE_TEXT

from book_analyzer.core import basic_stats, format_int, format_reading_time
from book_analyzer.ui.theme import get_stylesheet


def test_stats_after_load(loaded_window):
    stats = basic_stats(SAMPLE_TEXT)
    assert loaded_window.filename_label.text() == "demo.txt"
    assert loaded_window.stat_labels["chars"].text() == format_int(stats.chars)
    assert loaded_window.stat_labels["words"].text() == format_int(stats.words)
    assert loaded_window.stat_labels["pages_a4"].text() == str(stats.pages_a4)
    assert loaded_window.stat_labels["pages_a5"].text() == str(stats.pages_a5)
    assert loaded_window.stat_labels["time"].text() == format_reading_time(
        stats.reading_minutes
    )


def test_initial_state_no_file(main_window):
    assert main_window.filename_label.text() == "Файл не выбран"
    assert main_window.stat_labels["chars"].text() == "---"
    assert not main_window.continue_button.isVisible()


def test_continue_button_appears_with_existing_bookmark(main_window, config):
    config.save_bookmark("books/demo.txt", 1, 0.5)
    main_window.load_text(SAMPLE_TEXT, "books/demo.txt")
    assert main_window.continue_button.isVisible()


def test_open_reader_without_text_is_noop(main_window):
    assert main_window.open_reader() is None
    assert main_window.open_analytics() is None


def test_stylesheet_uses_theme_palette():
    assert "#2b2b2b" in get_stylesheet("Dark")  # bg_main Dark
    assert "#fdf6e3" in get_stylesheet("Sepia")  # bg_text Sepia
    assert "#2b2b2b" in get_stylesheet("UnknownTheme")  # fallback → Dark


def test_settings_dialog_saves_to_config(qtbot, loaded_window, config, monkeypatch):
    from book_analyzer.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(config, loaded_window)
    qtbot.addWidget(dialog)
    dialog.keyword_edit.setText("chapter")
    dialog.theme_radios["Sepia"].setChecked(True)
    dialog.font_size_spin.setValue(21)
    dialog.line_spacing_spin.setValue(150)

    # exec() диалога в offscreen не нужен: вызываем сохранение напрямую.
    monkeypatch.setattr(SettingsDialog, "accept", lambda self: None)
    dialog.save_and_apply()

    assert config.get("keyword") == "chapter"
    assert config.get("current_theme") == "Sepia"
    assert config.get("font_size") == 21
    assert config.get("line_spacing") == 150
    assert config.get("font_family") == dialog.font_combo.currentText()


def test_settings_empty_keyword_keeps_previous(qtbot, loaded_window, config, monkeypatch):
    from book_analyzer.ui.settings_dialog import SettingsDialog

    config.set("keyword", "глава")
    dialog = SettingsDialog(config, loaded_window)
    qtbot.addWidget(dialog)
    dialog.keyword_edit.setText("   ")
    monkeypatch.setattr(SettingsDialog, "accept", lambda self: None)
    dialog.save_and_apply()
    assert config.get("keyword") == "глава"


def test_settings_saved_closes_child_windows(qtbot, loaded_window):
    reader = loaded_window.open_reader()
    analytics = loaded_window.open_analytics()
    assert reader is not None and analytics is not None
    qtbot.addWidget(reader)
    qtbot.addWidget(analytics)
    reader.show()
    analytics.show()

    loaded_window._on_settings_saved()

    assert not reader.isVisible()
    assert not analytics.isVisible()
    assert loaded_window._reader_window is None
    assert loaded_window._analytics_window is None
