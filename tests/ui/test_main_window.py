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


def test_auto_theme_resolves_to_concrete():
    from book_analyzer.ui.theme import resolve_theme

    resolved = resolve_theme("Auto")
    assert resolved in ("Dark", "Light")  # системная схема или fallback Dark
    assert get_stylesheet("Auto") == get_stylesheet(resolved)
    assert resolve_theme("Sepia") == "Sepia"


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


def test_settings_saved_disposes_reader_and_analytics_pages(qtbot, loaded_window):
    # Страницы стека взаимоисключающи: сначала читалка, потом аналитика.
    reader = loaded_window.open_reader()
    assert reader is not None
    qtbot.addWidget(reader)
    assert loaded_window.on_home_page is False

    analytics = loaded_window.open_analytics()
    assert analytics is not None
    qtbot.addWidget(analytics)
    assert loaded_window.on_home_page is False

    loaded_window._on_settings_saved()

    assert loaded_window.on_home_page is True
    assert not analytics.isVisible()
    assert loaded_window._reader_window is None
    assert loaded_window._analytics_window is None


def test_recent_books_recorded_on_load(main_window, config, tmp_path):
    book = tmp_path / "recent.txt"
    book.write_text(SAMPLE_TEXT, encoding="utf-8")

    assert main_window.load_book(book) is True

    assert config.get("recent_books")[0] == str(book)
    assert config.get("last_book") == str(book)
    assert main_window.recent_book_paths()[0] == str(book)


def test_open_recent_book_resumes_bookmark(main_window, config, tmp_path):
    book = tmp_path / "recent.txt"
    book.write_text(SAMPLE_TEXT, encoding="utf-8")
    config.save_bookmark(str(book), 1, 0.0)

    reader = main_window.open_recent_book(book)

    assert reader is not None
    assert reader.current_chapter_index == 1
    assert main_window.on_home_page is False


def test_restore_last_book_autoopens_reader(qtbot, config, tmp_path):
    from book_analyzer.ui.main_window import MainWindow

    book = tmp_path / "last.txt"
    book.write_text(SAMPLE_TEXT, encoding="utf-8")
    config.set_many({"last_book": str(book)})
    config.save_bookmark(str(book), 2, 0.0)

    window = MainWindow(config)
    qtbot.addWidget(window)
    window.show()

    qtbot.waitUntil(lambda: window._reader_window is not None, timeout=3000)
    assert window.filepath == str(book)
    assert window._reader_window.current_chapter_index == 2
    assert window.on_home_page is False


def test_recent_item_shows_bookmark_progress(main_window, config, tmp_path):
    book = tmp_path / "recent.txt"
    book.write_text(SAMPLE_TEXT, encoding="utf-8")
    assert main_window.load_book(book) is True
    # SAMPLE_TEXT: преамбула + 3 главы = 4 раздела.
    assert config.get("book_meta")[str(book)]["chapters"] == 4

    config.save_bookmark(str(book), 1, 0.0)
    main_window._refresh_recent_books()

    assert "глава 2 из 4" in main_window.recent_books_list.item(0).text()


def test_analytics_is_stack_page_with_back(qtbot, loaded_window):
    analytics = loaded_window.open_analytics()
    assert analytics is not None
    assert loaded_window.on_home_page is False

    analytics.back_button.click()
    assert loaded_window.on_home_page is True


def test_settings_saves_keywords_list_and_toc_mode(qtbot, loaded_window, config, monkeypatch):
    from book_analyzer.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(config, loaded_window)
    qtbot.addWidget(dialog)
    dialog.keyword_edit.setText("глава, часть")
    dialog.toc_mode_combo.setCurrentIndex(dialog.toc_mode_combo.findData("regex"))
    dialog.toc_regex_edit.setText(r"^Глава\s+\d+\s*$")
    monkeypatch.setattr(SettingsDialog, "accept", lambda self: None)
    dialog.save_and_apply()

    assert config.get_keywords() == ["глава", "часть"]
    assert config.get("keywords") == ["глава", "часть"]
    assert config.get("toc_mode") == "regex"
    options = config.chapter_options()
    assert options["mode"] == "regex"
    assert options["pattern"] == r"^Глава\s+\d+\s*$"


def test_placeholder_cover_cached_and_invalidated_on_edit(main_window, tmp_path, monkeypatch):
    # Аудит производительности (#59): «корешок» рисуется один раз на книгу,
    # а не на каждую перерисовку; правка метаданных кэш сбрасывает.
    from PySide6.QtWidgets import QDialog

    import book_analyzer.ui.main_window as main_module

    book_path = tmp_path / "книга.txt"
    book_path.write_text("Глава 1\nТекст книги.\n", encoding="utf-8")
    assert main_window.load_book(str(book_path)) is True
    record = main_window._library.find_by_path(str(book_path))
    assert record is not None

    first = main_window._placeholder_cover(record)
    assert main_window._placeholder_cover(record) is first

    class _FakePropertiesDialog:
        def __init__(self, record, cover_pixmap, fallback_pixmap, parent):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def custom_title(self):
            return "Новое название"

        def custom_author(self):
            return ""

        def cover_action(self):
            return "keep", None

    monkeypatch.setattr(main_module, "BookPropertiesDialog", _FakePropertiesDialog)
    main_window._edit_book_properties(record)

    updated = main_window._library.get(record.book_id)
    assert updated is not None and updated.display_title == "Новое название"
    assert main_window._placeholder_cover(updated) is not first


def test_close_warns_when_config_not_saved(main_window, monkeypatch):
    # rc1-fix-1: выход с ошибкой записи конфига спрашивает, а не теряет молча.
    from PySide6.QtGui import QCloseEvent

    import book_analyzer.ui.main_window as main_module

    real_box = main_module.QMessageBox
    answers = iter([real_box.StandardButton.No, real_box.StandardButton.Yes])

    class _FakeMessageBox:
        @staticmethod
        def question(*args, **kwargs):
            return next(answers)
    _FakeMessageBox.StandardButton = real_box.StandardButton

    monkeypatch.setattr(main_module, "QMessageBox", _FakeMessageBox)
    try:
        main_window._config.last_save_error = "disk full"
        declined = QCloseEvent()
        main_window.closeEvent(declined)
        assert not declined.isAccepted()  # «Нет» — окно остаётся

        accepted = QCloseEvent()
        main_window.closeEvent(accepted)
        assert accepted.isAccepted()  # осознанный выход без сохранения
    finally:
        main_window._config.last_save_error = None


def test_folder_import_worker_failure_emits_failed(qtbot, monkeypatch):
    # rc1-fix-4 (P1-7): исключение импорта в воркере — сигнал failed,
    # run() не пробрасывает исключение (поток и диалог не зависают).
    from book_analyzer.ui.main_window import _FolderImportWorker

    class _ExplodingOwner:
        def import_books_from_folder(self, *args, **kwargs):
            raise OSError("папка пропала")

    worker = _FolderImportWorker(_ExplodingOwner(), "/nowhere", None, False)
    messages = []
    worker.failed.connect(messages.append)
    worker.run()  # синхронно: исключения наружу быть не должно
    assert messages and "папка пропала" in messages[0]
