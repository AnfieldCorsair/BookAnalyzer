"""Волна E: автопрокрутка, клавиатура/клик-зоны, бесшовные главы, память поиска."""

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent

LONG_BOOK = (
    "Глава 1\n" + "первое слово второе слово третье слово " * 150 + "\n"
    "Глава 2\n" + "альфа бета гамма дельта эпсилон " * 150 + "\n"
    "Глава 3\n" + "финал книги здесь " * 60 + "\n"
)


def _open(main_window, tmp_path):
    book = tmp_path / "long.txt"
    book.write_text(LONG_BOOK, encoding="utf-8")
    assert main_window.load_book(book) is True
    reader = main_window.open_reader()
    assert reader is not None
    reader.show()
    return reader


def _key(reader, key, modifiers=Qt.KeyboardModifier.NoModifier) -> bool:
    event = QKeyEvent(QEvent.Type.KeyPress, key, modifiers)
    return reader.eventFilter(reader.text_area, event)


def _click(reader, press_x: float, release_x: float) -> bool:
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(press_x, 20),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(release_x, 20),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    reader.eventFilter(reader.text_area, press)
    return reader.eventFilter(reader.text_area, release)


def _wheel(reader, delta_y: int) -> bool:
    event = QWheelEvent(
        QPointF(10, 10),
        QPointF(10, 10),
        QPoint(0, 0),
        QPoint(0, delta_y),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    return reader.eventFilter(reader.text_area, event)


def test_space_pages_and_seamless_chapters(main_window, tmp_path):
    reader = _open(main_window, tmp_path)
    bar = reader.text_area.verticalScrollBar()
    assert bar.maximum() > 0

    assert _key(reader, Qt.Key.Key_Space) is True
    assert bar.value() > 0

    bar.setValue(bar.maximum())
    assert _key(reader, Qt.Key.Key_Space) is True
    assert reader.current_chapter_index == 1  # конец главы — бесшовно дальше

    # Shift+Space на начале главы — назад на конец предыдущей.
    assert bar.value() == bar.minimum()
    assert _key(reader, Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier) is True
    assert reader.current_chapter_index == 0
    assert bar.value() == bar.maximum()

    assert _key(reader, Qt.Key.Key_End) is True
    assert reader.current_chapter_index == 2
    assert _key(reader, Qt.Key.Key_Home) is True
    assert reader.current_chapter_index == 0

    before = reader.typography_size_spin.value()
    assert _key(reader, Qt.Key.Key_Plus, Qt.KeyboardModifier.ControlModifier) is True
    assert reader.typography_size_spin.value() == before + 1


def test_seamless_wheel_only_at_boundaries(main_window, tmp_path):
    reader = _open(main_window, tmp_path)
    bar = reader.text_area.verticalScrollBar()

    bar.setValue(bar.maximum() // 2)
    assert _wheel(reader, -120) is False  # середина главы — обычная прокрутка
    assert reader.current_chapter_index == 0

    bar.setValue(bar.maximum())
    assert _wheel(reader, -120) is True
    assert reader.current_chapter_index == 1

    assert bar.value() == bar.minimum()
    assert _wheel(reader, 120) is True
    assert reader.current_chapter_index == 0


def test_click_zones_and_drag(main_window, tmp_path):
    reader = _open(main_window, tmp_path)
    bar = reader.text_area.verticalScrollBar()
    width = reader.text_area.viewport().width()

    assert _click(reader, width - 5, width - 5) is True
    assert bar.value() > 0

    before = bar.value()
    assert _click(reader, 5, 5) is True
    assert bar.value() < before

    # Перетаскивание через пол-экрана — не клик, страницы не листаем.
    before = bar.value()
    _click(reader, width - 5, width // 2)
    assert bar.value() == before

    reader.click_zones_box.setChecked(False)
    assert main_window._config.get("click_zones") is False
    _click(reader, width - 5, width - 5)
    assert bar.value() == before


def test_autoscroll_ticks_pause_and_end(main_window, tmp_path):
    reader = _open(main_window, tmp_path)
    main_window.activateWindow()
    bar = reader.text_area.verticalScrollBar()

    reader.autoscroll_speed_slider.setValue(240)
    reader._flush_pending_settings()  # запись скорости — дебаунсом (P0-7)
    assert main_window._config.get("autoscroll_speed") == 240
    assert reader.autoscroll_speed_label.text() == "240 px/s"

    reader.autoscroll_button.setChecked(True)
    assert reader._autoscroll_timer.isActive()
    reader._autoscroll_timer.stop()  # дальше только ручные тики — детерминированно

    start_value = bar.value()
    # #26: шаг считается по фактической дельте — отматываем отметку на 0.5 c.
    reader._autoscroll_last_tick -= 0.5
    reader._on_autoscroll_tick()
    assert bar.value() > start_value

    reader._mouse_pressed = True
    held_value = bar.value()
    reader._on_autoscroll_tick()
    assert bar.value() == held_value  # пауза, пока держим мышь
    reader._mouse_pressed = False

    bar.setValue(bar.maximum())
    reader._on_autoscroll_tick()
    assert reader.current_chapter_index == 1  # на конце главы — следующая

    reader.load_chapter(2)
    bar.setValue(bar.maximum())
    reader._on_autoscroll_tick()
    assert reader.autoscroll_button.isChecked() is False  # конец книги гасит автопрокрутку


def test_search_query_remembered_between_readers(main_window, tmp_path):
    reader = _open(main_window, tmp_path)
    reader.search_edit.setText("сигнал")
    reader.search_whole_word_box.setChecked(True)
    reader.run_global_search()

    reopened = main_window.open_reader()
    assert reopened is not None
    assert reopened.search_edit.text() == "сигнал"
    assert reopened.search_whole_word_box.isChecked()


# --- #26: дельта автопрокрутки, фокус, ширина зон, тач, шорткаты, лента -------


def test_autoscroll_step_scales_with_elapsed_time(main_window, tmp_path):
    reader = _open(main_window, tmp_path)
    main_window.activateWindow()
    bar = reader.text_area.verticalScrollBar()
    reader.autoscroll_speed_slider.setValue(240)
    reader.autoscroll_button.setChecked(True)
    reader._autoscroll_timer.stop()  # ручные тики

    before = bar.value()
    reader._autoscroll_last_tick -= 0.5  # «прошло» полсекунды
    reader._on_autoscroll_tick()
    step = bar.value() - before
    assert 100 <= step <= 140  # ~240 px/s * 0.5 c, не номинальный интервал


def test_autoscroll_pause_and_resume_on_focus_change(main_window, tmp_path):
    from PySide6.QtCore import QEvent as _QEvent

    reader = _open(main_window, tmp_path)
    main_window.activateWindow()
    reader.autoscroll_button.setChecked(True)
    assert reader._autoscroll_timer.isActive()

    # Имитируем паузу по потере фокуса (таймер погашен тиком): кнопка ещё
    # включена, возвращение фокуса перезапускает автопрокрутку с чистого отсчёта.
    reader._autoscroll_timer.stop()
    reader._autoscroll_last_tick = None
    reader.changeEvent(_QEvent(_QEvent.Type.ActivationChange))
    assert reader._autoscroll_timer.isActive()
    assert reader._autoscroll_last_tick is not None


def test_click_zone_width_configurable(main_window, tmp_path):
    reader = _open(main_window, tmp_path)
    bar = reader.text_area.verticalScrollBar()
    width = reader.text_area.viewport().width()
    reader.click_zone_width_slider.setValue(45)
    reader._flush_pending_settings()
    assert main_window._config.get("click_zone_percent") == 45

    # Клик на 30% ширины при зоне 45% — уже «левая зона»: страница назад некуда
    # (мы наверху), но событие поглощено; на 10% — тоже. Проверяем правую зону:
    bar.setValue(bar.maximum() // 2)
    before = bar.value()
    assert _click(reader, int(width * 0.7), int(width * 0.7)) is True  # > 55% — правая зона
    assert bar.value() > before

    reader.click_zone_width_slider.setValue(10)
    reader._flush_pending_settings()
    assert main_window._config.get("click_zone_percent") == 10
    bar.setValue(bar.maximum() // 2)
    before = bar.value()
    assert _click(reader, int(width * 0.7), int(width * 0.7)) is False  # вне 10%-зон
    assert bar.value() == before


def test_click_zones_ignore_touch_pointer(main_window, tmp_path):
    reader = _open(main_window, tmp_path)
    bar = reader.text_area.verticalScrollBar()
    width = reader.text_area.viewport().width()

    from PySide6.QtGui import QPointingDevice

    class _FakeTouch:
        @staticmethod
        def deviceType():
            return QPointingDevice.DeviceType.TouchScreen

    class _FakeMouse:
        @staticmethod
        def deviceType():
            return QPointingDevice.DeviceType.Mouse

    assert reader._is_touch_pointer_event(_FakeTouch()) is True
    assert reader._is_touch_pointer_event(_FakeMouse()) is False

    # Тач-нажатие у правого края страницу не листает.
    reader._is_touch_pointer_event = lambda event: True  # type: ignore[method-assign]
    before = bar.value()
    _click(reader, width - 5, width - 5)
    assert bar.value() == before


def test_hotkeys_ignored_while_typing_in_input(qtbot, main_window, tmp_path):
    reader = _open(main_window, tmp_path)
    bar = reader.text_area.verticalScrollBar()
    reader.search_edit.setFocus()
    assert reader.focusWidget() is reader.search_edit

    before = bar.value()
    qtbot.keyPress(reader.search_edit, Qt.Key.Key_Space)
    assert bar.value() == before  # пробел печатается в поиск, не листает
    assert reader.focus_mode is False
    qtbot.keyPress(reader.search_edit, Qt.Key.Key_F11)
    assert reader.focus_mode is False  # F11 в поле ввода фокус-режим не включает


def test_custom_shortcut_from_config(main_window, config, tmp_path):
    config.set("reader_shortcuts", {"page_forward": ["N"]})
    reader = _open(main_window, tmp_path)
    bar = reader.text_area.verticalScrollBar()

    assert _key(reader, Qt.Key.Key_N) is True
    assert bar.value() > 0
    # Дефолтный Space переназначен: больше не листает.
    before = bar.value()
    assert _key(reader, Qt.Key.Key_Space) is False
    assert bar.value() == before


def test_settings_shortcut_editor_roundtrip(config, qtbot):
    from PySide6.QtGui import QKeySequence

    from book_analyzer.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(config)
    qtbot.addWidget(dialog)
    edit = dialog.shortcut_edits["page_forward"]
    edit.setKeySequence(QKeySequence("N"))
    # Сброс возвращает дефолты карты в редакторы.
    dialog.shortcuts_reset_button.click()
    assert edit.keySequence().toString() == "Space"

    edit.setKeySequence(QKeySequence("N"))
    dialog.save_and_apply()
    assert config.get("reader_shortcuts")["page_forward"] == ["N"]
    # Пустой редактор = действие отключено.
    dialog2 = SettingsDialog(config)
    qtbot.addWidget(dialog2)
    dialog2.shortcut_edits["last_chapter"].setKeySequence(QKeySequence())
    dialog2.save_and_apply()
    assert config.get("reader_shortcuts")["last_chapter"] == []


MANY_CHAPTERS_BOOK = "".join(
    f"Глава {index + 1}\n" + ("слово за словом текст главы идёт дальше " * 40) + "\n"
    for index in range(30)
)


def test_continuous_tape_page_and_wheel_seamless(main_window, tmp_path):
    book = tmp_path / "many.txt"
    book.write_text(MANY_CHAPTERS_BOOK, encoding="utf-8")
    assert main_window.load_book(book) is True
    reader = main_window.open_reader()
    assert reader is not None
    reader.show()
    reader.continuous_mode_button.click()
    reader.load_chapter(0)
    assert reader._is_continuous()
    assert (len(reader._chapters) - 1) not in reader._loaded_chapters

    # Страницы вперёд до конца книги: лента догружает главы сама.
    for _ in range(400):
        if not reader._page_forward():
            break
    assert reader.current_chapter_index == len(reader._chapters) - 1
    assert (len(reader._chapters) - 1) in reader._loaded_chapters

    # И назад до первой главы.
    for _ in range(400):
        if not reader._page_backward():
            break
    assert reader.current_chapter_index == 0

    # Колесо за нижним краем ленты догружает следующую главу.
    reader.load_chapter(0)
    bar = reader.text_area.verticalScrollBar()
    loaded_before = len(reader._loaded_chapters)
    bar.setValue(bar.maximum())
    handled = _wheel(reader, -120)
    if len(reader._loaded_chapters) == loaded_before:
        assert handled is False  # нечего догружать — край книги
    else:
        assert handled is True
