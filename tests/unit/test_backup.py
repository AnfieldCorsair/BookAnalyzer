"""Формат ZIP-бэкапа библиотеки: round-trip, строгий манифест, толерантные записи."""

import json
import zipfile

import pytest

from book_analyzer.core.annotations import Annotation
from book_analyzer.core.backup import (
    BACKUP_FORMAT,
    BackupError,
    read_backup_zip,
    write_backup_zip,
)
from book_analyzer.core.library import build_record

NOW = "2026-12-26T10:00:00+00:00"


def _book(book_id="book1", path="/books/book.txt"):
    return build_record(
        book_id=book_id, path=path, title="Книга", author="Автор", now=NOW
    )


def _annotation(annotation_id="ann1", quote="важная цитата"):
    return Annotation(
        book_path="/books/book.txt",
        chapter_index=1,
        quote=quote,
        note="заметка",
        book_id="book1",
        id=annotation_id,
        created_at=NOW,
        updated_at=NOW,
    )


def _manifest(**overrides):
    data = {
        "format": BACKUP_FORMAT,
        "version": 1,
        "app_version": "1.0.0a6",
        "exported_at": NOW,
        "books": 0,
        "annotations": 0,
        "covers": 0,
    }
    data.update(overrides)
    return json.dumps(data)


def _write_raw_zip(path, entries):
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in entries.items():
            archive.writestr(name, payload)
    return path


def test_round_trip_preserves_everything(tmp_path):
    books = [_book(), _book("book2", "/books/other.epub")]
    annotations = [_annotation(), _annotation("ann2", "другая цитата")]
    covers = {"book1.jpg": b"\xff\xd8jpeg", "book2.png": b"\x89PNG"}

    target = tmp_path / "backup.zip"
    summary = write_backup_zip(
        target, books, annotations, covers, exported_at=NOW, app_version="1.0.0a6"
    )

    assert (summary.books, summary.annotations, summary.covers) == (2, 2, 2)
    with zipfile.ZipFile(target) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json"))
    assert {
        "manifest.json",
        "library.json",
        "annotations.json",
        "covers/book1.jpg",
        "covers/book2.png",
    } <= names
    assert manifest["format"] == BACKUP_FORMAT
    assert manifest["version"] == 1
    assert (manifest["books"], manifest["annotations"], manifest["covers"]) == (2, 2, 2)

    data = read_backup_zip(target)
    assert list(data.books) == books
    assert list(data.annotations) == annotations
    assert data.covers == covers
    assert data.exported_at == NOW
    assert data.app_version == "1.0.0a6"
    assert data.skipped_books == data.skipped_annotations == data.skipped_covers == 0


def test_write_sanitizes_cover_names(tmp_path):
    target = tmp_path / "backup.zip"
    summary = write_backup_zip(
        target, [], [], {"../evil.jpg": b"x", "": b"y", "/": b"z"}
    )

    assert summary.covers == 1
    data = read_backup_zip(target)
    assert data.covers == {"evil.jpg": b"x"}


def test_read_rejects_non_zip_and_missing_file(tmp_path):
    not_zip = tmp_path / "fake.zip"
    not_zip.write_text("это не архив", encoding="utf-8")
    with pytest.raises(BackupError, match="не является ZIP"):
        read_backup_zip(not_zip)

    with pytest.raises(BackupError, match="не найден"):
        read_backup_zip(tmp_path / "missing.zip")


def test_read_rejects_missing_or_foreign_manifest(tmp_path):
    no_manifest = _write_raw_zip(tmp_path / "a.zip", {"library.json": "{}"})
    with pytest.raises(BackupError, match="manifest.json"):
        read_backup_zip(no_manifest)

    foreign = _write_raw_zip(
        tmp_path / "b.zip", {"manifest.json": _manifest(format="other-app")}
    )
    with pytest.raises(BackupError, match="не резервная копия"):
        read_backup_zip(foreign)


def test_read_rejects_future_and_versionless_manifest(tmp_path):
    future = _write_raw_zip(
        tmp_path / "future.zip", {"manifest.json": _manifest(version=2)}
    )
    with pytest.raises(BackupError, match="более новой версией"):
        read_backup_zip(future)

    versionless = _write_raw_zip(
        tmp_path / "noversion.zip",
        {"manifest.json": json.dumps({"format": BACKUP_FORMAT})},
    )
    with pytest.raises(BackupError, match="без версии"):
        read_backup_zip(versionless)

    broken = _write_raw_zip(tmp_path / "broken.zip", {"manifest.json": "{не json"})
    with pytest.raises(BackupError, match="повреждён"):
        read_backup_zip(broken)


def test_read_rejects_malformed_payloads(tmp_path):
    bad_books = _write_raw_zip(
        tmp_path / "badbooks.zip",
        {"manifest.json": _manifest(), "library.json": "мусор"},
    )
    with pytest.raises(BackupError, match="library.json"):
        read_backup_zip(bad_books)

    bad_annotations = _write_raw_zip(
        tmp_path / "badann.zip",
        {"manifest.json": _manifest(), "annotations.json": '{"annotations": 5}'},
    )
    with pytest.raises(BackupError, match="annotations.json"):
        read_backup_zip(bad_annotations)


def test_read_tolerates_bad_records_and_missing_files(tmp_path):
    payload_books = {
        "version": 1,
        "books": [_book().to_dict(), {"book_id": "x"}, 42],
    }
    payload_annotations = {
        "version": 1,
        "annotations": [
            _annotation().to_dict(),
            {"book_path": "/books/book.txt", "chapter_index": 0, "quote": "  "},
        ],
    }
    target = _write_raw_zip(
        tmp_path / "mixed.zip",
        {
            "manifest.json": _manifest(),
            "library.json": json.dumps(payload_books),
            "annotations.json": json.dumps(payload_annotations),
        },
    )

    data = read_backup_zip(target)

    assert [b.book_id for b in data.books] == ["book1"]
    assert data.skipped_books == 2
    assert [a.id for a in data.annotations] == ["ann1"]
    assert data.skipped_annotations == 1

    only_manifest = _write_raw_zip(
        tmp_path / "empty.zip", {"manifest.json": _manifest()}
    )
    empty = read_backup_zip(only_manifest)
    assert empty.books == () and empty.annotations == () and empty.covers == {}


def test_read_covers_defuses_paths_and_skips_oversized(tmp_path, monkeypatch):
    from book_analyzer.core import backup

    monkeypatch.setattr(backup, "MAX_COVER_SIZE", 4)
    target = _write_raw_zip(
        tmp_path / "covers.zip",
        {
            "manifest.json": _manifest(),
            "covers/ok.jpg": b"1234",
            "covers/../../evil.txt": b"bad",
            "covers/big.jpg": b"12345",
            "other/ignore.txt": b"not a cover",
        },
    )

    data = read_backup_zip(target)

    # Имя с обходом свелось к базовому; oversized пропущена; чужой каталог — мимо.
    assert data.covers == {"ok.jpg": b"1234", "evil.txt": b"bad"}
    assert data.skipped_covers == 1
