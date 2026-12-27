"""Библиотека: домен записей, стор, обложки EPUB, подробное чтение."""

import json

import pytest
from epub_sample import make_epub_bytes, xhtml

from book_analyzer.core import (
    BookRecord,
    build_record,
    extract_cover,
    guess_title,
    iter_book_files,
    read_book_full_detailed,
    sort_records,
    title_from_filename,
)
from book_analyzer.library_store import LibraryStore, normalize_book_path

JPEG_BYTES = b"\xff\xd8\xff\xe0fake-jpeg-payload"


def epub_with_cover():
    return make_epub_bytes(
        {"ch1.xhtml": xhtml("<h1>Глава 1</h1><p>Текст книги.</p>")},
        title="Моя Электронная Книга",
        author="Автор Электронный",
        cover=("cover.jpg", JPEG_BYTES, "image/jpeg"),
    )


# --- домен -------------------------------------------------------------------


def test_record_roundtrip_and_strict_from_dict():
    record = build_record(
        book_id="abc",
        path="/books/x.epub",
        title="Книга",
        author="Автор",
        format="epub",
        chapters=3,
        words=100,
        size_bytes=42,
        now="2026-01-01T00:00:00+00:00",
    )
    assert BookRecord.from_dict(record.to_dict()) == record
    with pytest.raises(ValueError):
        BookRecord.from_dict({"path": "/x"})
    with pytest.raises(TypeError):
        BookRecord.from_dict({"book_id": "a", "path": "/x", "chapters": "много"})
    with pytest.raises(TypeError):
        BookRecord.from_dict({"book_id": "a", "path": "/x", "words": True})


def test_guess_title_and_filename():
    assert guess_title("Мастер и Маргарита\nГлава 1\nОн шёл.", "fb") == "Мастер и Маргарита"
    assert guess_title("Глава 1\nОн шёл молча по улице.", "fb") == "fb"
    assert guess_title("Он шёл молча по улице.", "fb") == "fb"  # проза с точкой
    assert title_from_filename("my_great-book.epub") == "my great book"


def test_build_record_title_fallback_and_sorting():
    record = build_record(book_id="id", path="/books/my-book.txt", text="Глава 1\nТекст.")
    assert record.title == "my book"
    records = [
        build_record(
            book_id="1", path="/a.txt", title="Бета", author="Яков", now="2026-01-02T00:00:00+00:00"
        ),
        build_record(
            book_id="2",
            path="/b.txt",
            title="Альфа",
            author="Анна",
            now="2026-01-03T00:00:00+00:00",
        ),
        build_record(book_id="3", path="/c.txt", title="Гамма", now="2026-01-01T00:00:00+00:00"),
    ]
    assert [r.book_id for r in sort_records(records, "recent")] == ["2", "1", "3"]
    assert [r.book_id for r in sort_records(records, "title")] == ["2", "1", "3"]
    # Без автора — в конец сортировки по автору.
    assert [r.book_id for r in sort_records(records, "author")] == ["2", "1", "3"]


# --- стор --------------------------------------------------------------------


def _record(book_id="id1", path="/books/a.txt", **kw):
    return build_record(
        book_id=book_id, path=path, title="Книга", now="2026-01-01T00:00:00+00:00", **kw
    )


def test_store_upsert_dedup_by_book_id_and_path(tmp_path):
    store = LibraryStore(tmp_path / "library.json", tmp_path / "covers")
    store.upsert(_record())
    # Тот же book_id, другой путь (книгу перенесли) — одна запись, новый путь.
    # Путь — настоящий абсолютный: захардкоженный "/books/…" на Windows
    # резолвится от текущего диска и тест становится платформенно-зависимым.
    moved_path = str(tmp_path / "moved" / "a.txt")
    moved = store.upsert(_record(path=moved_path), now="2026-01-02T00:00:00+00:00")
    assert len(store.list_books()) == 1
    assert moved.path == normalize_book_path(moved_path)
    assert moved.added_at.startswith("2026-01-01")
    assert moved.last_opened_at.startswith("2026-01-02")
    # Новый book_id по тому же пути (файл изменился) — заменяет, а не дублирует.
    store.upsert(_record(book_id="id2", path=moved_path))
    assert [r.book_id for r in store.list_books()] == ["id2"]
    # Перезачитанное с диска состояние совпадает.
    reloaded = LibraryStore(tmp_path / "library.json", tmp_path / "covers")
    assert [r.book_id for r in reloaded.list_books()] == ["id2"]


def test_store_cover_write_and_remove(tmp_path):
    store = LibraryStore(tmp_path / "library.json", tmp_path / "covers")
    saved = store.upsert(_record(), cover_data=(JPEG_BYTES, "image/jpeg"))
    assert saved.cover == "id1.jpg"
    assert (tmp_path / "covers" / "id1.jpg").read_bytes() == JPEG_BYTES
    # SVG QPixmap не покажет — стор отказывается, книга остаётся без обложки.
    svg_only = store.upsert(
        _record(book_id="id2", path="/books/b.epub"), cover_data=(b"<svg/>", "image/svg+xml")
    )
    assert svg_only.cover == ""
    # Повторный upsert той же книги без байтов обложки её не стирает.
    reopened = store.upsert(_record())
    assert reopened.cover == "id1.jpg"
    assert store.remove("id1") is True
    assert not (tmp_path / "covers" / "id1.jpg").exists()
    assert store.get("id1") is None


def test_store_tolerates_corrupt_entries_and_backs_up(tmp_path):
    path = tmp_path / "library.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "books": [
                    _record().to_dict(),
                    {"битая": True},
                    "мусор",
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = LibraryStore(path, tmp_path / "covers")
    assert [r.book_id for r in store.list_books()] == ["id1"]
    store.upsert(_record(book_id="id2", path="/books/b.txt"))
    backup = tmp_path / "library.json.bak"
    assert backup.exists()
    assert "битая" in backup.read_text(encoding="utf-8")


def test_store_rejects_future_version_but_backs_up(tmp_path):
    path = tmp_path / "library.json"
    path.write_text('{"version": 99, "books": []}', encoding="utf-8")
    store = LibraryStore(path, tmp_path / "covers")
    assert store.list_books() == []
    store.upsert(_record())
    assert (tmp_path / "library.json.bak").exists()


def test_store_missing_version_read_as_current(tmp_path):
    # Hardening (бета): файл библиотеки без version читается как текущий.
    path = tmp_path / "library.json"
    path.write_text(
        '{"books": [{"book_id": "b1", "path": "/x.txt", "title": "Книга"}]}',
        encoding="utf-8",
    )
    store = LibraryStore(path, tmp_path / "covers")
    assert [b.book_id for b in store.list_books()] == ["b1"]


# --- EPUB-обложки и подробное чтение -----------------------------------------


def test_extract_cover_from_epub():
    assert extract_cover(epub_with_cover()) == (JPEG_BYTES, "image/jpeg")
    no_cover = make_epub_bytes({"ch1.xhtml": xhtml("<p>Текст</p>")})
    assert extract_cover(no_cover) is None
    assert extract_cover(b"not an archive") is None


def test_read_book_full_detailed_epub_and_txt(tmp_path):
    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(epub_with_cover())
    loaded = read_book_full_detailed(epub_path)
    assert loaded.format == "epub"
    assert loaded.title == "Моя Электронная Книга"
    assert loaded.author == "Автор Электронный"
    assert loaded.cover == (JPEG_BYTES, "image/jpeg")
    assert loaded.book_id and loaded.size_bytes == epub_path.stat().st_size
    assert loaded.chapters and len(loaded.chapters) == 1

    txt_path = tmp_path / "book.txt"
    txt_path.write_text("Глава 1\nТекст книги.", encoding="utf-8")
    loaded_txt = read_book_full_detailed(txt_path)
    assert loaded_txt.format == "txt"
    assert loaded_txt.chapters is None
    assert loaded_txt.title == "" and loaded_txt.cover is None
    assert loaded_txt.book_id != loaded.book_id


# --- коллекции и импорт папкой -------------------------------------------------


def test_record_collection_roundtrip_and_legacy_default():
    record = build_record(book_id="id", path="/books/a.txt", title="Книга", collection="Фантастика")
    assert BookRecord.from_dict(record.to_dict()) == record
    legacy = record.to_dict()
    del legacy["collection"]  # записи формата до коллекций
    assert BookRecord.from_dict(legacy).collection == ""


def test_iter_book_files_recursive_sorted(tmp_path):
    (tmp_path / "b.epub").write_bytes(b"x")
    (tmp_path / "A.TXT").write_text("текст", encoding="utf-8")
    (tmp_path / "notes.md").write_text("не книга", encoding="utf-8")
    sub = tmp_path / "вложенная"
    sub.mkdir()
    (sub / "c.txt").write_text("текст", encoding="utf-8")
    found = iter_book_files(tmp_path)
    assert [p.name for p in found] == [
        "A.TXT",
        "b.epub",
        "notes.md",
        "c.txt",
    ]  # #18: .md теперь тоже книга
    assert iter_book_files(tmp_path / "нет-такой") == []


def test_store_collection_set_preserve_and_clear(tmp_path):
    store = LibraryStore(tmp_path / "library.json", tmp_path / "covers")
    store.upsert(_record(collection="Фантастика"))
    assert store.collections() == ["Фантастика"]
    # Обычное открытие (запись без коллекции) метку не сбрасывает.
    reopened = store.upsert(_record())
    assert reopened.collection == "Фантастика"
    # Явная очистка работает.
    cleared = store.set_collection("id1", "  ")
    assert cleared.collection == ""
    assert store.collections() == []
    assert store.set_collection("нет-такого", "X") is None


# --- перепривязка пропавшей книги -------------------------------------------


def test_find_file_by_book_id_in_known_folders(tmp_path):
    from book_analyzer.core import book_id_for_bytes, find_file_by_book_id

    data = b"some book bytes"
    book_id = book_id_for_bytes(data)
    nested = tmp_path / "sub" / "deep"
    nested.mkdir(parents=True)
    moved = nested / "renamed.txt"
    moved.write_bytes(data)
    (tmp_path / "other.txt").write_bytes(b"other")

    assert find_file_by_book_id(book_id, [tmp_path]) == moved
    assert find_file_by_book_id("0" * 64, [tmp_path]) is None
    assert find_file_by_book_id("", [tmp_path]) is None
    assert find_file_by_book_id(book_id, [tmp_path / "missing"]) is None
    # Предохранитель по числу осмотренных файлов.
    assert find_file_by_book_id(book_id, [tmp_path], max_files=1) is None


def test_update_path_preserves_metadata(tmp_path):
    store = LibraryStore(tmp_path / "library.json", tmp_path / "covers")
    record = build_record(
        book_id="abc",
        path="/old/book.epub",
        title="Книга",
        author="Автор",
        format="epub",
        chapters=3,
        words=100,
        size_bytes=42,
        now="2026-01-01T00:00:00+00:00",
    )
    record = store.upsert(record, now="2026-01-01T00:00:00+00:00")
    store.set_collection("abc", "Классика")

    updated = store.update_path("abc", "/new place/book.epub")

    assert updated is not None
    assert updated.path.lower().endswith("book.epub")
    assert updated.book_id == "abc"
    assert updated.title == "Книга"
    assert updated.collection == "Классика"
    assert store.get("abc") == updated
    assert store.update_path("missing", "/x") is None


# --- #18: операции над коллекциями -------------------------------------------


def test_store_collection_rename_merge_delete_many(tmp_path):
    store = LibraryStore(tmp_path / "library.json", tmp_path / "covers")
    for book_id, coll in (("a", "Фантастика"), ("b", "Фантастика"), ("c", "Классика")):
        store.upsert(_record(book_id=book_id, path=f"/books/{book_id}.txt", collection=coll))

    assert store.rename_collection("Фантастика", "Фэнтези") == 2
    assert store.collections() == ["Классика", "Фэнтези"]

    assert store.merge_collection("Классика", "Фэнтези") == 1
    assert store.collections() == ["Фэнтези"]

    assert store.set_collection_many(["a", "missing"], "") == 1
    assert store.get("a").collection == ""
    assert store.collections() == ["Фэнтези"]

    assert store.delete_collection("Фэнтези") == 2
    assert store.collections() == []
    assert all(not r.collection for r in store.list_books())


def test_library_save_tmp_name_contains_pid(tmp_path, monkeypatch):
    # rc1-fix-1: tmp-имя стора с pid — два экземпляра не трут друг другу файл.
    import book_analyzer.library_store as store_module

    store = LibraryStore(tmp_path / "library.json", tmp_path / "covers")
    store.upsert(
        build_record(book_id="x1", path="/b/x.txt", title="X", now="2026-01-01T00:00:00+00:00"),
        save=False,
    )
    seen = []

    def flaky_dump(obj, fh, **kwargs):
        seen.extend(p.name for p in tmp_path.glob("*.424242.tmp"))
        raise OSError("boom")

    monkeypatch.setattr("os.getpid", lambda: 424242)
    monkeypatch.setattr(store_module.json, "dump", flaky_dump)
    assert store.save() is False
    assert seen == ["library.json.424242.tmp"]
    assert store.last_save_error
