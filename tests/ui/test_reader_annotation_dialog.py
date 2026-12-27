"""Диалог заметки (#56): цитата, текст, цвет, прыжок; потоки создания/правки."""

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QDialog, QPushButton

from book_analyzer.ui.reader_window import _AnnotationDialog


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


def _button_by_text(dialog, text):
    for button in dialog.findChildren(QPushButton):
        if button.text() == text:
            return button
    raise AssertionError(f"кнопка {text!r} не найдена")


# --- сам диалог ----------------------------------------------------------------


def test_annotation_dialog_fields(qtbot):
    dialog = _AnnotationDialog(
        quote="цитата целиком", note="текст заметки", color="blue", allow_jump=True
    )
    qtbot.addWidget(dialog)
    assert dialog.quote_edit.isReadOnly()  # цитата — якорь, не правится
    assert dialog.quote_edit.toPlainText() == "цитата целиком"
    assert dialog.note_edit.toPlainText() == "текст заметки"
    assert dialog.color_key() == "blue"

    _button_by_text(dialog, "Розовый").click()
    assert dialog.color_key() == "pink"
    _button_by_text(dialog, "Жёлтый").click()
    assert dialog.color_key() == "yellow"


def test_annotation_dialog_jump_button(qtbot):
    dialog = _AnnotationDialog(quote="q", allow_jump=True)
    qtbot.addWidget(dialog)
    assert not dialog.jump_requested
    _button_by_text(dialog, "Перейти к цитате").click()
    assert dialog.jump_requested
    assert dialog.result() == int(QDialog.DialogCode.Accepted)


def test_annotation_dialog_no_jump_when_creating(qtbot):
    dialog = _AnnotationDialog(quote="q", allow_jump=False)
    qtbot.addWidget(dialog)
    assert _find_button_texts(dialog) and "Перейти к цитате" not in _find_button_texts(dialog)


def _find_button_texts(dialog):
    return [b.text() for b in dialog.findChildren(QPushButton)]


# --- потоки читалки --------------------------------------------------------------


def test_create_note_flow_applies_note_and_color(qtbot, loaded_window, monkeypatch):
    reader = loaded_window.open_reader()
    assert reader is not None
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")

    captured = {}

    def fake_prompt(*, quote, note, color, allow_jump):
        captured.update(quote=quote, note=note, color=color, allow_jump=allow_jump)
        return "моя заметка", "green", False

    monkeypatch.setattr(reader, "_prompt_annotation", fake_prompt)
    reader._create_note_from_selection()

    assert captured["quote"] == "Химик"
    assert captured["allow_jump"] is False  # прыжок не нужен: мы уже у цитаты
    annotations = reader.annotations_for_book()
    assert len(annotations) == 1
    assert annotations[0].note == "моя заметка"
    assert annotations[0].color == "green"


def test_create_note_cancel_removes_new_annotation(qtbot, loaded_window, monkeypatch):
    reader = loaded_window.open_reader()
    assert reader is not None
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    monkeypatch.setattr(reader, "_prompt_annotation", lambda **kw: None)

    reader._create_note_from_selection()
    assert reader.annotations_for_book() == []


def test_create_note_cancel_keeps_existing_annotation(qtbot, loaded_window, monkeypatch):
    reader = loaded_window.open_reader()
    assert reader is not None
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    existing = reader.create_annotation_from_selection(note="уже было")
    assert existing is not None

    select_quote(reader, 1, "Химик")  # то же выделение снова
    monkeypatch.setattr(reader, "_prompt_annotation", lambda **kw: None)
    reader._create_note_from_selection()

    annotations = reader.annotations_for_book()
    assert [a.id for a in annotations] == [existing.id]
    assert annotations[0].note == "уже было"


def test_edit_flow_updates_and_jumps(qtbot, loaded_window, monkeypatch):
    reader = loaded_window.open_reader()
    assert reader is not None
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    annotation = reader.create_annotation_from_selection(note="старая")
    assert annotation is not None

    jumps = []
    monkeypatch.setattr(
        reader, "jump_to_annotation", lambda aid: jumps.append(aid) or True
    )
    monkeypatch.setattr(
        reader,
        "_prompt_annotation",
        lambda **kw: ("новая заметка", "blue", True),
    )
    reader._edit_annotation(annotation)

    stored = reader._annotations.get(annotation.id)
    assert stored is not None
    assert stored.note == "новая заметка"
    assert stored.color == "blue"
    assert jumps == [annotation.id]


def test_edit_flow_cancel_changes_nothing(qtbot, loaded_window, monkeypatch):
    reader = loaded_window.open_reader()
    assert reader is not None
    reader.load_chapter(1)
    select_quote(reader, 1, "Химик")
    annotation = reader.create_annotation_from_selection(note="старая", color="pink")
    assert annotation is not None

    jumps = []
    monkeypatch.setattr(
        reader, "jump_to_annotation", lambda aid: jumps.append(aid) or True
    )
    monkeypatch.setattr(reader, "_prompt_annotation", lambda **kw: None)
    reader._edit_annotation(annotation)

    stored = reader._annotations.get(annotation.id)
    assert stored is not None
    assert stored.note == "старая"
    assert stored.color == "pink"
    assert jumps == []
