"""Журнал отмен заметок: многоуровневость, redo, переживание перезапуска."""

import book_analyzer.annotations_store as store_module
from book_analyzer.annotations_store import AnnotationStore
from book_analyzer.core.annotations import Annotation

TS = "2026-01-01T00:00:00+00:00"


def _ann(ann_id, quote, note=""):
    return Annotation(
        book_path="/books/b.txt",
        chapter_index=0,
        quote=quote,
        note=note,
        id=ann_id,
        created_at=TS,
        updated_at=TS,
    )


def _store(tmp_path):
    return AnnotationStore(
        tmp_path / "annotations.json", tmp_path / "annotations_undo.json"
    )


def _ids(store):
    return sorted(a.id for a in store.all())


def test_add_undo_redo_is_multilevel(tmp_path):
    store = _store(tmp_path)
    store.add(_ann("a1", "первая цитата"))
    store.add(_ann("a2", "вторая цитата"))
    assert store.can_undo and not store.can_redo

    assert store.undo().id == "a2"
    assert _ids(store) == ["a1"]
    assert store.undo().id == "a1"
    assert _ids(store) == []
    assert store.undo() is None

    assert store.redo().id == "a1"
    assert store.redo().id == "a2"
    assert _ids(store) == ["a1", "a2"]
    assert store.redo() is None


def test_delete_undo_restores_annotation(tmp_path):
    store = _store(tmp_path)
    store.add(_ann("a1", "цитата", note="заметка"))
    assert store.remove("a1") is True
    assert store.all() == []

    restored = store.undo()
    assert restored.id == "a1"
    assert restored.note == "заметка"
    assert _ids(store) == ["a1"]

    assert store.redo().id == "a1"
    assert store.all() == []


def test_update_undo_restores_previous_state(tmp_path):
    store = _store(tmp_path)
    original = _ann("a1", "цитата", note="старая")
    store.add(original)

    edited = Annotation.from_dict(original.to_dict())
    edited.touch(note="новая", color="pink")
    assert store.update(edited) is True
    assert store.get("a1").note == "новая"

    store.undo()
    assert store.get("a1").note == "старая"
    assert store.get("a1").color == "yellow"

    store.redo()
    assert store.get("a1").note == "новая"
    assert store.get("a1").color == "pink"


def test_journal_survives_restart(tmp_path):
    first = _store(tmp_path)
    first.add(_ann("a1", "цитата", note="перезапуск"))
    first.remove("a1")

    reopened = _store(tmp_path)  # новый экземпляр поверх тех же файлов
    assert reopened.can_undo
    assert reopened.undo().id == "a1"
    assert reopened.get("a1").note == "перезапуск"
    # И сам файл заметок восстановлен undo'ом на диске:
    assert _ids(_store(tmp_path)) == ["a1"]


def test_new_operation_clears_redo(tmp_path):
    store = _store(tmp_path)
    store.add(_ann("a1", "первая цитата"))
    store.undo()
    assert store.can_redo

    store.add(_ann("a2", "вторая цитата"))
    assert not store.can_redo
    assert store.redo() is None
    assert _ids(store) == ["a2"]


def test_duplicate_add_is_not_journaled(tmp_path):
    store = _store(tmp_path)
    store.add(_ann("a1", "цитата"))
    again = store.add(_ann("a2", "цитата"))  # тот же текст — дубль a1
    assert again.id == "a1"

    assert store.undo().id == "a1"
    assert store.undo() is None  # вторая запись в журнале не появилась


def test_add_many_is_not_journaled_but_clears_redo(tmp_path):
    store = _store(tmp_path)
    assert store.add_many([_ann("a1", "раз"), _ann("a2", "два")]) == 2
    assert not store.can_undo
    assert store.undo() is None

    store.add(_ann("a3", "три"))
    store.undo()
    assert store.can_redo
    store.add_many([_ann("a4", "четыре")])
    assert not store.can_redo


def test_journal_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(store_module, "MAX_UNDO_ENTRIES", 3)
    store = _store(tmp_path)
    for index in range(5):
        store.add(_ann(f"a{index}", f"цитата номер {index}"))

    undone = []
    while (annotation := store.undo()) is not None:
        undone.append(annotation.id)
    assert undone == ["a4", "a3", "a2"]  # глубже капа журнал не помнит


def test_broken_journal_is_tolerated(tmp_path):
    journal = tmp_path / "annotations_undo.json"
    journal.write_text("{мусор", encoding="utf-8")
    store = _store(tmp_path)
    assert not store.can_undo
    assert store.undo() is None
