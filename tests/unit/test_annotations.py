"""Заметки: доменная модель ядра, якоря цитат, JSON-стор."""

import json
import logging
import sys
from pathlib import Path

import pytest

from book_analyzer.annotations_store import AnnotationStore, normalize_book_path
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
    annotation = make_annotation(prefix="первый ", suffix=" второй", note="важно", color="blue")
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


def test_from_dict_rejects_unfixable_garbage():
    with pytest.raises(ValueError):
        Annotation.from_dict({"quote": "текст", "chapter_index": "мусор"})
    with pytest.raises(ValueError):
        Annotation.from_dict({"quote": "текст", "chapter_index": -1})
    with pytest.raises(ValueError):
        Annotation.from_dict({"quote": "текст", "chapter_index": 1.5})
    with pytest.raises(ValueError):
        Annotation.from_dict({"quote": "текст", "chapter_index": True})
    with pytest.raises(ValueError):
        Annotation.from_dict({"chapter_index": 0})  # нет цитаты
    with pytest.raises(ValueError):
        Annotation.from_dict({"quote": "   ", "chapter_index": 0})


def test_store_skips_garbage_entries_and_keeps_valid(tmp_path, caplog):
    path = tmp_path / "annotations.json"
    payload = {
        "version": 1,
        "annotations": [
            {"quote": "мусорный индекс", "chapter_index": "не число"},
            {"quote": "минус", "chapter_index": -3},
            {"chapter_index": 0},  # без цитаты
            "вообще не словарь",
            {"quote": "живая", "chapter_index": 2, "book_path": "books/a.txt"},
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="book_analyzer.annotations_store"):
        store = AnnotationStore(path)  # не должен упасть
    assert [a.quote for a in store.all()] == ["живая"]
    assert "Пропущено битых записей" in caplog.text


def test_store_future_version_not_loaded_and_file_kept(tmp_path):
    path = tmp_path / "annotations.json"
    original = json.dumps(
        {"version": 2, "annotations": [{"quote": "из будущего", "chapter_index": 0}]},
        ensure_ascii=False,
    )
    path.write_text(original, encoding="utf-8")
    store = AnnotationStore(path)
    assert store.all() == []  # версия 2 молча как 1 не читается
    assert path.read_text(encoding="utf-8") == original  # сам не трогает
    store.add(make_annotation(quote="новая"))
    backup = path.with_name("annotations.json.bak")
    assert backup.exists()
    assert json.loads(backup.read_text(encoding="utf-8"))["version"] == 2
    reloaded = AnnotationStore(path)
    assert [a.quote for a in reloaded.all()] == ["новая"]


def test_store_missing_version_read_as_current(tmp_path):
    # Hardening (бета): файл без поля version (доформатный/ручной) читаем
    # как текущий формат, а не отбрасываем все данные.
    path = tmp_path / "annotations.json"
    path.write_text('{"annotations": [{"quote": "x", "chapter_index": 0}]}', encoding="utf-8")
    assert [a.quote for a in AnnotationStore(path).all()] == ["x"]


def test_store_corrupt_file_backed_up_before_overwrite(tmp_path):
    path = tmp_path / "annotations.json"
    path.write_text("{ не json", encoding="utf-8")
    store = AnnotationStore(path)
    assert store.all() == []
    store.add(make_annotation(quote="первая"))
    backup = path.with_name("annotations.json.bak")
    assert backup.read_text(encoding="utf-8") == "{ не json"
    assert [a.quote for a in AnnotationStore(path).all()] == ["первая"]


def test_store_partial_garbage_backed_up(tmp_path):
    path = tmp_path / "annotations.json"
    payload = {
        "version": 1,
        "annotations": [
            {"quote": "битая", "chapter_index": "мусор"},
            {"quote": "живая", "chapter_index": 0},
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    store = AnnotationStore(path)
    assert [a.quote for a in store.all()] == ["живая"]
    store.add(make_annotation(quote="ещё"))
    backup = json.loads(path.with_name("annotations.json.bak").read_text(encoding="utf-8"))
    assert len(backup["annotations"]) == 2  # оригинал с битой записью цел


def test_store_save_failure_is_reported_not_swallowed(tmp_path, caplog):
    blocker = tmp_path / "blocker"
    blocker.write_text("файл, а не папка", encoding="utf-8")
    store = AnnotationStore(blocker / "annotations.json")
    with caplog.at_level(logging.WARNING, logger="book_analyzer.annotations_store"):
        assert store.save() is False
    assert store.last_save_error  # причина доступна UI
    assert "Не удалось сохранить" in caplog.text


def test_store_normalizes_book_path(tmp_path):
    store = AnnotationStore(tmp_path / "annotations.json")
    store.add(make_annotation(book_path="books/../books/a.txt", quote="цитата"))
    expected = str((Path.cwd() / "books" / "a.txt").resolve())
    if sys.platform.startswith("win"):  # normalize_book_path кейсфолдит на Windows
        expected = expected.casefold()
    assert store.list_for_book("books/a.txt")[0].quote == "цитата"
    assert store.list_for_book(expected)[0].quote == "цитата"
    assert store.list_for_book("./books/a.txt")[0].quote == "цитата"
    assert normalize_book_path("books/a.txt") == expected
    assert normalize_book_path(None) == ""


def test_store_add_dedupes_same_quote_in_same_chapter(tmp_path):
    store = AnnotationStore(tmp_path / "annotations.json")
    first = store.add(make_annotation(quote="повтор"))
    again = store.add(make_annotation(quote="повтор"))
    assert again.id == first.id
    assert len(store.list_for_book("books/a.txt")) == 1
    store.add(make_annotation(quote="повтор", chapter_index=2))
    assert len(store.list_for_book("books/a.txt")) == 2  # другая глава — можно
    assert store.find_duplicate("books/a.txt", 1, "повтор") is first
    assert store.find_duplicate("books/a.txt", 1, "другое") is None


def test_resolve_anchor_partial_context_after_edit():
    original = "Кот сидит повтор тихо. Пёс сидит повтор громко."
    anchor = create_anchor(original, "повтор", near=original.index("Пёс"))
    assert anchor is not None
    _start, _end, prefix, suffix = anchor
    annotation = make_annotation(prefix=prefix, suffix=suffix)
    # Текст правили: «сидит» → «лежит» у нужного вхождения; суффикс цел.
    edited = "Кот сидит повтор тихо. Пёс лежит повтор громко."
    resolved = resolve_anchor(edited, annotation)
    assert resolved is not None
    start, end = resolved
    assert edited[start:end] == "повтор"
    assert start == edited.index("Пёс лежит") + len("Пёс лежит ")


def test_duplicate_detection_normalizes_whitespace(tmp_path):
    store = AnnotationStore(tmp_path / "annotations.json")
    first = store.add(make_annotation(quote="фраза   с\nразными   пробелами"))
    again = store.add(make_annotation(quote="фраза с разными пробелами"))
    assert again.id == first.id  # одна заметка, не две
    assert len(store.list_for_book("books/a.txt")) == 1


def test_book_id_matching_and_legacy_path_migration(tmp_path):
    path = tmp_path / "annotations.json"
    payload = {
        "version": 1,
        "annotations": [
            {  # легаси: только относительный путь, без book_id
                "quote": "старая заметка",
                "chapter_index": 0,
                "book_path": "books/legacy.txt",
            },
            {  # книга переехала: путь другой, id тот же
                "quote": "переехавшая",
                "chapter_index": 0,
                "book_path": "/old/place/moved.txt",
                "book_id": "content-hash-1",
            },
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    store = AnnotationStore(path)
    found = store.list_for_book("books/legacy.txt", "content-hash-1")
    assert {a.quote for a in found} == {"старая заметка", "переехавшая"}
    legacy_in_memory = next(a for a in store.all() if a.quote == "старая заметка")
    assert legacy_in_memory.book_id == "content-hash-1"  # мигрировала в памяти
    store.add(make_annotation(quote="новая"))  # сохранение пишет id на диск
    reloaded = AnnotationStore(path)
    legacy = next(a for a in reloaded.all() if a.quote == "старая заметка")
    assert legacy.book_id == "content-hash-1"


def test_store_rejects_string_version(tmp_path):
    path = tmp_path / "annotations.json"
    path.write_text(
        '{"version": "1", "annotations": [{"quote": "x", "chapter_index": 0}]}',
        encoding="utf-8",
    )
    assert AnnotationStore(path).all() == []


def test_export_markdown_color_labels_and_heading_escaping():
    annotations = [
        make_annotation(chapter_index=0, quote="строка", color="pink"),
    ]
    text = export_markdown(annotations, ["# Глава с решёткой"], "# Книга\n## Подделка заголовка")
    assert text.splitlines()[0] == "# \\# Книга ## Подделка заголовка"
    assert "\n## Подделка заголовка" not in text  # инъекции структуры нет
    assert "## \\# Глава с решёткой" in text
    assert "*Цвет выделения: Розовый*" in text


def test_normalize_book_path_is_cached(tmp_path):
    # Аудит производительности (#59): resolve() ходит в ФС и вызывался
    # тысячами раз за перерисовку библиотеки — результат кэшируется.
    from book_analyzer.annotations_store import _normalize_book_path_cached

    _normalize_book_path_cached.cache_clear()
    book = tmp_path / "книга.txt"
    first = normalize_book_path(str(book))
    second = normalize_book_path(book)  # Path на входе — тот же ключ строки
    assert first == second
    info = _normalize_book_path_cached.cache_info()
    assert info.hits >= 1
    assert normalize_book_path(None) == ""
    assert normalize_book_path("   ") == ""
