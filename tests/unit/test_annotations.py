"""Заметки: доменная модель ядра, якоря цитат, JSON-стор."""

from book_analyzer.annotations_store import AnnotationStore
from book_analyzer.core.annotations import (
    Annotation,
    create_anchor,
    export_markdown,
    resolve_anchor,
)


def make_annotation(**kwargs):
    defaults = {
        "book_path": "books/a.txt",
        "chapter_index": 1,
        "quote": "повтор",
    }
    return Annotation(**{**defaults, **kwargs})


def test_annotation_dict_roundtrip():
    annotation = make_annotation(
        prefix="первый ", suffix=" второй", note="важно", color="blue"
    )
    restored = Annotation.from_dict(annotation.to_dict())
    assert restored == annotation


def test_from_dict_tolerates_garbage():
    restored = Annotation.from_dict({"quote": "текст", "color": "neon", "chapter_index": "2"})
    assert restored.color == "yellow"  # неизвестный цвет → дефолт
    assert restored.chapter_index == 2
    assert restored.id  # сгенерирован


def test_touch_updates_note_color_and_timestamp():
    annotation = make_annotation()
    before = annotation.updated_at
    annotation.touch(note="новая", color="green")
    assert annotation.note == "новая"
    assert annotation.color == "green"
    assert annotation.updated_at >= before
    annotation.touch(color="bogus")
    assert annotation.color == "green"


def test_create_anchor_picks_nearest_occurrence():
    content = "повтор в начале и повтор в конце"
    start, end, prefix, _suffix = create_anchor(content, "повтор", near=len(content) - 3)
    assert content[start:end] == "повтор"
    assert start > 10  # выбрано второе вхождение
    assert prefix.endswith("и ")
    assert content[start - len(prefix) : start] == prefix


def test_create_anchor_missing_returns_none():
    assert create_anchor("abc", "") is None
    assert create_anchor("abc", "   ") is None
    assert create_anchor("abc", "xyz") is None


def test_resolve_anchor_uses_context_to_disambiguate():
    content = "Альфа повтор один. Бета повтор два."
    anchor = create_anchor(content, "повтор", near=content.index("Бета"))
    assert anchor is not None
    _start, _end, prefix, suffix = anchor
    annotation = make_annotation(prefix=prefix, suffix=suffix)
    resolved = resolve_anchor(content, annotation)
    assert resolved is not None
    start, end = resolved
    assert content[start:end] == "повтор"
    assert start == content.index("Бета") + len("Бета ")


def test_resolve_anchor_missing_quote():
    assert resolve_anchor("другой текст", make_annotation()) is None


def test_export_markdown_groups_by_chapter():
    annotations = [
        make_annotation(chapter_index=1, quote="строка\nдве", note="мысль"),
        make_annotation(chapter_index=0, quote="преамбула"),
    ]
    text = export_markdown(annotations, ["Вступление", "Глава 1"], "a.txt")
    assert "# a.txt" in text
    assert "## Вступление" in text
    assert "## Глава 1" in text
    assert "> преамбула" in text
    assert "> строка" in text and "> две" in text
    assert "мысль" in text
    # Группы по возрастанию глав.
    assert text.index("Вступление") < text.index("Глава 1")


def test_store_persists_and_reloads(tmp_path):
    path = tmp_path / "annotations.json"
    store = AnnotationStore(path)
    assert store.list_for_book("books/a.txt") == []

    first = store.add(make_annotation(quote="первая"))
    store.add(make_annotation(book_path="books/b.txt", quote="чужая"))
    assert [a.quote for a in store.list_for_book("books/a.txt")] == ["первая"]

    first.touch(note="обновлено")
    assert store.update(first) is True
    assert store.update(make_annotation(id="missing")) is False

    reloaded = AnnotationStore(path)
    assert reloaded.get(first.id).note == "обновлено"
    assert reloaded.remove(first.id) is True
    assert reloaded.remove(first.id) is False
    assert AnnotationStore(path).list_for_book("books/a.txt") == []


def test_store_corrupted_file_starts_empty(tmp_path):
    path = tmp_path / "annotations.json"
    path.write_text("{ не json", encoding="utf-8")
    store = AnnotationStore(path)
    assert store.all() == []
    store.add(make_annotation())
    assert len(AnnotationStore(path).all()) == 1


def test_store_ignores_entries_without_quote(tmp_path):
    path = tmp_path / "annotations.json"
    path.write_text(
        '{"version": 1, "annotations": [{"chapter_index": 0}, {"quote": "ok"}]}',
        encoding="utf-8",
    )
    store = AnnotationStore(path)
    assert store.list_for_book(None) == []  # None-путь безопасен
    assert [a.quote for a in store.all()] == ["ok"]
