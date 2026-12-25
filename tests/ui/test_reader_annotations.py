"""Заметки и выделения в читалке: создание, панель, переходы, экспорт."""

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QMenu, QMessageBox
from sample_data import SAMPLE_TEXT

import book_analyzer.ui.reader_window as reader_module
from book_analyzer.annotations_store import AnnotationStore
from book_analyzer.core.annotations import HIGHLIGHT_COLOR_LABELS


def open_sample_reader(loaded_window):
    reader = loaded_window.open_reader()
    assert reader is not None
    return reader


def select_quote(reader, chapter_index, quote):
    """Выделить цитату в главе программно (как пользователь мышью)."""
    chapter = reader.chapters[chapter_index]
    start = chapter.content.index(quote)
    header = len(chapter.title) + 2
    base = reader._doc_position(chapter_index, 0) if reader.reading_mode == "continuous" else header
    cursor = QTextCursor(reader.text_area.document())
    cursor.setPosition(base + start)
    cursor.setPosition(base + start + len(quote), QTextCursor.KeepAnchor)
    reader.text_area.setTextCursor(cursor)
    return start


def test_create_annotation_from_selection_applies_color(qtbot, loaded_window, config):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    start = select_quote(reader, 1, "Химик")

    annotation = reader.create_annotation_from_selection(color="green", note="герой")

    assert annotation is not None
    assert annotation.chapter_index == 1
    assert annotation.quote == "Химик"
    assert annotation.note == "герой"
    assert config.annotations_path.exists()
    stored = reader.annotations_for_book()
    assert [a.id for a in stored] == [annotation.id]

    header = len(reader.chapters[1].title) + 2
    probe = QTextCursor(reader.text_area.document())
    probe.setPosition(header + start + 1)
    assert probe.charFormat().background().color().name() == "#6a994e"


def test_create_without_selection_is_noop(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    assert reader.create_annotation_from_selection() is None
    assert reader.annotations_for_book() == []


def test_annotations_panel_lists_and_jumps(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "громко")
    annotation = reader.create_annotation_from_selection()
    assert annotation is not None

    reader.load_chapter(3)
    reader.annotations_button.click()
    assert reader.annotations_pane.isVisible()
    assert reader.annotations_list.count() == 1
    assert "громко" in reader.annotations_list.item(0).text()

    reader._on_annotation_item_clicked(reader.annotations_list.item(0))
    assert reader.current_chapter_index == 1
    assert reader.text_area.textCursor().selectedText() == "громко"


def test_update_note_and_remove(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    annotation = reader.create_annotation_from_selection()
    assert annotation is not None

    assert reader.update_annotation(annotation.id, note="важный персонаж") is True
    assert reader._annotations.get(annotation.id).note == "важный персонаж"
    assert reader.update_annotation("missing-id", note="x") is False

    assert reader.remove_annotation(annotation.id) is True
    assert reader.annotations_for_book() == []
    assert reader.annotations_list.count() == 0


def test_export_markdown_includes_quote_and_note(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    assert reader.create_annotation_from_selection(note="герой") is not None

    text = reader.export_annotations_markdown()
    assert "## Глава 1" in text
    assert "> Химик" in text or "Химик" in text
    assert "герой" in text
    assert SAMPLE_TEXT  # sanity фикстуры


def test_create_in_continuous_mode_maps_to_chapter(qtbot, loaded_window):
    loaded_window.load_text(SAMPLE_TEXT, "books/demo.txt")
    reader = open_sample_reader(loaded_window)
    reader.continuous_mode_button.click()
    qtbot.processEvents() if hasattr(qtbot, "processEvents") else None

    # Лента ленивая: глава 2 подгружается переходом к ней (как скроллом).
    reader.load_chapter(2)
    select_quote(reader, 2, "Сигнала")
    annotation = reader.create_annotation_from_selection(color="blue")

    assert annotation is not None
    assert annotation.chapter_index == 2
    assert annotation.quote == "Сигнала"
    assert annotation in reader.annotations_for_book()


def test_annotations_survive_reader_reopen(qtbot, loaded_window, config):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    assert reader.create_annotation_from_selection(note="заметка") is not None

    resumed = loaded_window.open_reader()
    assert resumed is not None
    assert len(resumed.annotations_for_book()) == 1
    assert resumed.annotations_for_book()[0].note == "заметка"


def _background_at(reader, chapter_index, content_offset):
    probe = QTextCursor(reader.text_area.document())
    probe.setPosition(reader._doc_position(chapter_index, content_offset))
    return probe.charFormat().background().color().name()


def test_duplicate_selection_returns_existing(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    first = reader.create_annotation_from_selection()
    assert first is not None
    select_quote(reader, 1, "Химик")
    again = reader.create_annotation_from_selection(note="дописать заметку")
    assert again is not None and again.id == first.id
    assert len(reader.annotations_for_book()) == 1
    assert again.note == "дописать заметку"


def test_too_long_selection_rejected_with_warning(
    qtbot, loaded_window, monkeypatch
):
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args) or None),
    )
    long_text = "Глава 1\n" + "длинныйфрагмент " * 200  # ~3400 знаков
    loaded_window.load_text(long_text, "books/long.txt")
    reader = open_sample_reader(loaded_window)
    header = reader._header_len(0)
    cursor = QTextCursor(reader.text_area.document())
    cursor.setPosition(header)
    cursor.setPosition(header + 2500, QTextCursor.KeepAnchor)
    reader.text_area.setTextCursor(cursor)

    assert reader.create_annotation_from_selection() is None
    assert reader.annotations_for_book() == []
    assert warnings and "Слишком длинное выделение" in warnings[0][1]


def test_delete_from_pane_asks_confirmation(qtbot, loaded_window, monkeypatch):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    assert reader.create_annotation_from_selection() is not None
    reader.annotations_button.click()
    reader.annotations_list.setCurrentRow(0)

    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.No),
    )
    reader.delete_annotation_button.click()
    assert len(reader.annotations_for_book()) == 1  # «Нет» — ничего не стёрто

    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes),
    )
    reader.delete_annotation_button.click()
    assert reader.annotations_for_book() == []
    assert reader.undo_annotation_button.isEnabled()  # удаление отменяемо


def test_context_menu_russian_colors_and_confirmed_delete(
    qtbot, loaded_window, monkeypatch
):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    annotation = reader.create_annotation_from_selection()
    assert annotation is not None
    # Курсор внутри уже существующего выделения, без системного выделения.
    start = reader.chapters[1].content.index("Химик")
    probe = QTextCursor(reader.text_area.document())
    probe.setPosition(reader._doc_position(1, start + 1))
    reader.text_area.setTextCursor(probe)

    captured = {}

    class FakeMenu(QMenu):
        def exec(self, _pos=None):
            captured["menu"] = self

    monkeypatch.setattr(reader_module, "QMenu", FakeMenu)
    click_pos = reader.text_area.cursorRect(reader.text_area.textCursor()).center()
    reader._on_text_context_menu(click_pos)
    menu = captured["menu"]
    all_actions = []
    queue = list(menu.actions())
    while queue:
        action = queue.pop(0)
        all_actions.append(action)
        if action.menu() is not None:
            queue.extend(action.menu().actions())
    labels = {a.text() for a in all_actions}
    assert set(HIGHLIGHT_COLOR_LABELS.values()) <= labels  # русские подписи
    assert not {"yellow", "green", "blue", "pink"} & labels  # не английские ключи
    assert not reader.annotations_list.item(0).icon().isNull()  # индикатор цвета

    delete_action = next(a for a in all_actions if a.text() == "Удалить выделение")
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.No),
    )
    delete_action.trigger()
    assert len(reader.annotations_for_book()) == 1
    answers = iter(
        [QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No]  # undo — нет
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **k: next(answers)),
    )
    delete_action.trigger()
    assert reader.annotations_for_book() == []


def test_recolor_clears_previous_background(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    start = select_quote(reader, 1, "Химик")
    annotation = reader.create_annotation_from_selection(color="yellow")
    assert annotation is not None
    assert _background_at(reader, 1, start + 1) == "#d9b23a"

    # Чужой «призрачный» фон поверх диапазона — перекраска обязана его убрать.
    from PySide6.QtGui import QColor, QTextCharFormat

    ghost = QTextCharFormat()
    ghost.setBackground(QColor("#ff00ff"))
    cursor = QTextCursor(reader.text_area.document())
    cursor.setPosition(reader._doc_position(1, start))
    cursor.setPosition(reader._doc_position(1, start + 5), QTextCursor.KeepAnchor)
    cursor.mergeCharFormat(ghost)

    assert reader.update_annotation(annotation.id, color="blue") is True
    assert _background_at(reader, 1, start + 1) == "#527a9e"


def test_annotations_search_filters_list(qtbot, loaded_window):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    assert reader.create_annotation_from_selection(note="герой истории") is not None
    reader.load_chapter(2)
    select_quote(reader, 2, "Сигнала")
    assert reader.create_annotation_from_selection(note="маяк") is not None

    reader.annotations_button.click()
    assert reader.annotations_list.count() == 2
    reader.annotations_search_edit.setText("ГЕРОЙ")  # по заметке, регистр не важен
    assert reader.annotations_list.count() == 1
    reader.annotations_search_edit.setText("сигнал")  # по цитате
    assert reader.annotations_list.count() == 1
    reader.annotations_search_edit.setText("")
    assert reader.annotations_list.count() == 2


def test_jump_in_continuous_mode_does_not_reload(
    qtbot, loaded_window, monkeypatch
):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    annotation = reader.create_annotation_from_selection()
    assert annotation is not None
    reader.continuous_mode_button.click()  # документ ленты построен один раз
    reader.load_chapter(3)

    calls = []
    original_load = reader.load_chapter

    def counting_load(*args, **kwargs):
        calls.append(args)
        return original_load(*args, **kwargs)

    monkeypatch.setattr(reader, "load_chapter", counting_load)
    assert reader.jump_to_annotation(annotation.id) is True
    assert calls == []  # без пересборки/перезагрузки документа
    assert reader.text_area.textCursor().selectedText() == "Химик"


def test_resolve_anchor_cached_between_applies(
    qtbot, loaded_window, monkeypatch
):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    assert reader.create_annotation_from_selection() is not None

    real_resolve = reader_module.resolve_anchor
    calls = []

    def counting_resolve(content, annotation):
        calls.append(annotation.id)
        return real_resolve(content, annotation)

    monkeypatch.setattr(reader_module, "resolve_anchor", counting_resolve)
    reader._apply_annotation_formatting()
    reader._apply_annotation_formatting()
    assert len(calls) <= 1


def test_export_to_unwritable_path_warns(
    qtbot, loaded_window, monkeypatch, tmp_path
):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    assert reader.create_annotation_from_selection() is not None

    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args) or None),
    )
    assert reader.export_annotations_to_file(str(tmp_path)) is False  # это папка
    assert warnings and "Экспорт не выполнен" in warnings[0][1]
    ok_path = tmp_path / "notes.md"
    assert reader.export_annotations_to_file(str(ok_path)) is True
    assert "Химик" in ok_path.read_text(encoding="utf-8")


def test_delete_undo_redo_round_trip(qtbot, loaded_window, monkeypatch):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    annotation = reader.create_annotation_from_selection(note="верни меня")
    assert annotation is not None
    reader.annotations_button.click()
    reader.annotations_list.setCurrentRow(0)

    # Один вопрос-подтверждение на удаление; отмена — кнопкой/шорткатом.
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes),
    )
    reader.delete_annotation_button.click()
    assert reader.annotations_for_book() == []
    assert reader.undo_annotation_button.isEnabled()

    reader.undo_annotation_button.click()
    restored = reader.annotations_for_book()
    assert [a.id for a in restored] == [annotation.id]
    assert restored[0].note == "верни меня"
    assert reader.redo_annotation_button.isEnabled()

    reader.redo_annotation_button.click()
    assert reader.annotations_for_book() == []
    reader.undo_annotation_button.click()
    assert [a.id for a in reader.annotations_for_book()] == [annotation.id]


def test_save_failure_warns_user(qtbot, loaded_window, monkeypatch):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)

    def failing_save(self):
        self.last_save_error = "OSError: disk full"
        return False

    monkeypatch.setattr(AnnotationStore, "save", failing_save)
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args) or None),
    )
    select_quote(reader, 1, "Химик")
    assert reader.create_annotation_from_selection() is not None
    assert warnings and "Заметки не сохранены" in warnings[0][1]


def test_save_failure_warns_on_update_and_remove(
    qtbot, loaded_window, monkeypatch
):
    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    annotation = reader.create_annotation_from_selection()
    assert annotation is not None

    def failing_save(self):
        self.last_save_error = "OSError: disk full"
        return False

    monkeypatch.setattr(AnnotationStore, "save", failing_save)
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args) or None),
    )
    assert reader.update_annotation(annotation.id, note="не ляжет на диск") is True
    assert reader.remove_annotation(annotation.id) is True
    titles = [w[1] for w in warnings]
    assert titles.count("Заметки не сохранены") == 2


def test_chapter_text_not_tinted_by_cursor_format_after_annotation(
    qtbot, loaded_window
):
    # Регрессия: setPlainText наследовал char-формат курсора — после
    # зелёного выделения следующая глава заливалась его фоном целиком,
    # а в непрерывном режиме зеленела вся лента.
    from PySide6.QtCore import Qt

    reader = open_sample_reader(loaded_window)
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    assert reader.create_annotation_from_selection(color="green") is not None
    # Курсор свёрнут внутри залитого диапазона — как после создания
    # аннотации в UI (наследование идёт от формата виджета, не документа).
    collapsed = QTextCursor(reader.text_area.document())
    collapsed.setPosition(reader.text_area.textCursor().selectionStart())
    reader.text_area.setTextCursor(collapsed)

    def bg_style_at(pos):
        doc = reader.text_area.document()
        cursor = QTextCursor(doc)
        cursor.setPosition(min(pos, doc.characterCount() - 1))
        return cursor.charFormat().background().style()

    reader.load_chapter(2)
    assert bg_style_at(5) == Qt.BrushStyle.NoBrush  # чужая глава чистая

    reader.load_chapter(1)
    start = (
        len(reader.chapters[1].title)
        + 2
        + reader.chapters[1].content.index("Химик")
    )
    assert bg_style_at(0) == Qt.BrushStyle.NoBrush  # заголовок не красится
    assert bg_style_at(start + 1) != Qt.BrushStyle.NoBrush  # а само слово — да

    reader.continuous_mode_button.click()
    assert bg_style_at(0) == Qt.BrushStyle.NoBrush  # и лента не зеленеет целиком
