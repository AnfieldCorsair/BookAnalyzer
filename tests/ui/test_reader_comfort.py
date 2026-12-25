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
    assert main_window._config.get("autoscroll_speed") == 240
    assert reader.autoscroll_speed_label.text() == "240 px/s"

    reader.autoscroll_button.setChecked(True)
    assert reader._autoscroll_timer.isActive()
    reader._autoscroll_timer.stop()  # дальше только ручные тики — детерминированно

    start_value = bar.value()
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
