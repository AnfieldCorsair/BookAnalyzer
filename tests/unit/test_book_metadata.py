"""Пользовательские метаданные книги: оверрайды названия/автора/обложки (#56)."""

import pytest

from book_analyzer.core import BookRecord, build_record, sort_records
from book_analyzer.library_store import LibraryStore

JPEG_BYTES = b"\xff\xd8\xff\xe0fake-jpeg-payload"
PNG_BYTES = b"\x89PNG\r\n\x1a\nfake-png-payload"
NOW = "2026-01-01T00:00:00+00:00"


def _record(**overrides):
    params = {
        "book_id": "book1",
        "path": "/books/book1.epub",
        "title": "Выведенное название",
        "author": "Выведенный автор",
        "format": "epub",
        "cover": "book1.jpg",
        "now": NOW,
    }
    params.update(overrides)
    return build_record(**params)


@pytest.fixture()
def store(tmp_path):
    return LibraryStore(tmp_path / "library.json", tmp_path / "covers")


# --- домен -------------------------------------------------------------------


def test_display_values_fall_back_to_derived():
    record = _record()
    assert record.display_title == "Выведенное название"
    assert record.display_author == "Выведенный автор"
    assert record.effective_cover == "book1.jpg"


def test_display_values_prefer_customs():
    record = _record(
        custom_title="Моё название",
        custom_author="Мой автор",
        custom_cover="book1-custom.png",
    )
    assert record.display_title == "Моё название"
    assert record.display_author == "Мой автор"
    assert record.effective_cover == "book1-custom.png"


def test_custom_fields_roundtrip_and_legacy_records():
    record = _record(custom_title="Моё", custom_cover="book1-custom.jpg")
    payload = record.to_dict()
    assert payload["custom_title"] == "Моё"
    assert payload["custom_cover"] == "book1-custom.jpg"
    assert BookRecord.from_dict(payload) == record

    legacy = dict(payload)
    for key in ("custom_title", "custom_author", "custom_cover"):
        legacy.pop(key)
    restored = BookRecord.from_dict(legacy)
    assert restored.custom_title == ""
    assert restored.custom_author == ""
    assert restored.custom_cover == ""
    assert restored.display_title == record.title


def test_sort_uses_display_values():
    renamed = _record(book_id="a", title="Яяя", custom_title="Ааа")
    plain = _record(book_id="b", title="Ббб")
    ordered = sort_records([renamed, plain], "title")
    assert [r.book_id for r in ordered] == ["a", "b"]  # своё название сортирует

    authored = _record(book_id="c", title="Ввв", author="", custom_author="Ааа")
    plain2 = _record(book_id="d", title="Ггг", author="Ббб")
    ordered = sort_records([plain2, authored], "author")
    assert [r.book_id for r in ordered] == ["c", "d"]


# --- стор --------------------------------------------------------------------


def test_set_and_clear_custom_title_author(store, tmp_path):
    store.upsert(_record())
    updated = store.set_custom_title("book1", "  Своё название  ")
    assert updated is not None
    assert updated.custom_title == "Своё название"  # обрезан по краям
    assert updated.display_title == "Своё название"

    updated = store.set_custom_author("book1", "Свой автор")
    assert updated is not None and updated.display_author == "Свой автор"

    cleared = store.set_custom_title("book1", "")
    assert cleared is not None
    assert cleared.custom_title == ""
    assert cleared.display_title == "Выведенное название"  # снова из файла

    assert store.set_custom_title("нет-такой", "X") is None

    reloaded = LibraryStore(tmp_path / "library.json", tmp_path / "covers")
    kept = reloaded.get("book1")
    assert kept is not None
    assert kept.display_author == "Свой автор"
    assert kept.display_title == "Выведенное название"


def test_upsert_preserves_customs_on_reopen(store):
    store.upsert(_record(custom_title="Моё", custom_author="Мой"))
    # Обычное открытие: свежая запись из файла (без оверрайдов).
    reopened = _record(title="Новое выведенное", author="Новый автор")
    merged = store.upsert(reopened)
    assert merged.custom_title == "Моё"
    assert merged.custom_author == "Мой"
    assert merged.title == "Новое выведенное"  # выведенные обновились
    assert merged.display_title == "Моё"


def test_upsert_does_not_transfer_customs_on_hash_change(store):
    store.upsert(_record(custom_title="Моё"))
    # Файл по тому же пути изменился: новый book_id, запись заменяется.
    changed = _record(book_id="book2", title="Изменившаяся книга")
    merged = store.upsert(changed)
    assert merged.book_id == "book2"
    assert merged.custom_title == ""
    assert merged.display_title == "Изменившаяся книга"
    assert store.get("book1") is None


def test_restore_record_with_customs_into_empty_store(store):
    archived = _record(custom_title="Архивное", custom_cover="book1-custom.jpg")
    merged = store.upsert(archived, save=False)
    assert merged.display_title == "Архивное"
    assert merged.effective_cover == "book1-custom.jpg"


def test_custom_cover_write_replace_clear(store, tmp_path):
    store.upsert(_record())

    updated = store.set_custom_cover("book1", JPEG_BYTES, ".jpeg")
    assert updated is not None
    assert updated.custom_cover == "book1-custom.jpg"  # .jpeg нормализован
    assert updated.effective_cover == "book1-custom.jpg"
    written = tmp_path / "covers" / "book1-custom.jpg"
    assert written.read_bytes() == JPEG_BYTES
    assert store.custom_cover_path(updated) == written

    # Замена расширения удаляет прежний файл.
    replaced = store.set_custom_cover("book1", PNG_BYTES, "png")
    assert replaced is not None
    assert replaced.custom_cover == "book1-custom.png"
    assert not written.exists()
    assert (tmp_path / "covers" / "book1-custom.png").exists()

    cleared = store.clear_custom_cover("book1")
    assert cleared is not None
    assert cleared.custom_cover == ""
    assert cleared.effective_cover == "book1.jpg"  # снова встроенная
    assert not (tmp_path / "covers" / "book1-custom.png").exists()
    assert store.custom_cover_path(cleared) is None


def test_custom_cover_rejects_bad_input(store):
    store.upsert(_record())
    assert store.set_custom_cover("book1", JPEG_BYTES, ".exe") is None
    assert store.set_custom_cover("book1", b"", ".jpg") is None
    assert store.set_custom_cover("нет-такой", JPEG_BYTES, ".jpg") is None
    record = store.get("book1")
    assert record is not None and record.custom_cover == ""


def test_remove_deletes_custom_cover_file(store, tmp_path):
    store.upsert(_record())
    store.set_custom_cover("book1", JPEG_BYTES, ".jpg")
    custom = tmp_path / "covers" / "book1-custom.jpg"
    assert custom.is_file()
    assert store.remove("book1") is True
    assert not custom.exists()
