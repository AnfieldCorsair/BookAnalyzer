"""Резервная копия библиотеки: экспорт/импорт ZIP через главное окно."""

from pathlib import Path

import pytest
from epub_sample import make_epub_bytes, xhtml
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QFileDialog, QMessageBox

from book_analyzer.annotations_store import AnnotationStore
from book_analyzer.config import ConfigManager
from book_analyzer.core import BackupError, read_backup_zip
from book_analyzer.core.annotations import Annotation
from book_analyzer.ui.main_window import MainWindow


def _jpeg_bytes() -> bytes:
    pixmap = QPixmap(30, 40)
    pixmap.fill(QColor("#336699"))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert pixmap.save(buffer, "JPG")
    return bytes(buffer.data())


def _seed_window(main_window, tmp_path) -> tuple[Path, str]:
    """EPUB с обложкой в библиотеке + одна заметка; возвращает (путь книги, book_id)."""
    book = tmp_path / "ebook.epub"
    book.write_bytes(
        make_epub_bytes(
            {"ch1.xhtml": xhtml("<h1>Глава 1</h1><p>Текст электронной книги.</p>")},
            title="Электронная Книга",
            author="Электронный Автор",
            cover=("cover.jpg", _jpeg_bytes(), "image/jpeg"),
        )
    )
    assert main_window.load_book(book) is True
    record = main_window.library_books()[0]
    AnnotationStore(main_window._config.annotations_path).add(
        Annotation(
            book_path=str(book),
            chapter_index=0,
            quote="Текст электронной книги",
            note="важно",
            book_id=record.book_id,
            id="ann-backup-1",
        )
    )
    return book, record.book_id


def test_export_backup_collects_library_annotations_and_covers(
    main_window, tmp_path
):
    _book_path, book_id = _seed_window(main_window, tmp_path)
    target = tmp_path / "backup.zip"

    summary = main_window.export_backup(target)

    assert (summary.books, summary.annotations, summary.covers) == (1, 1, 1)
    data = read_backup_zip(target)
    assert [b.book_id for b in data.books] == [book_id]
    assert [a.id for a in data.annotations] == ["ann-backup-1"]
    assert list(data.covers) == [data.books[0].cover]


def _fresh_window(qtbot, tmp_path, name):
    config = ConfigManager(tmp_path / name / "config.json")
    window = MainWindow(config)
    qtbot.addWidget(window)
    window.show()
    return window


def test_import_backup_restores_into_fresh_window(main_window, qtbot, tmp_path):
    _book_path, book_id = _seed_window(main_window, tmp_path)
    target = tmp_path / "backup.zip"
    main_window.export_backup(target)

    other = _fresh_window(qtbot, tmp_path, "other")
    summary = other.import_backup(target)

    assert (summary.books_added, summary.books_updated) == (1, 0)
    assert summary.annotations_added == 1
    assert summary.covers_written == 1
    records = other.library_books()
    assert [r.book_id for r in records] == [book_id]
    assert records[0].title == "Электронная Книга"
    assert (other._library.covers_dir / records[0].cover).is_file()
    annotations = AnnotationStore(other._config.annotations_path).all()
    assert [a.id for a in annotations] == ["ann-backup-1"]
    assert other.recent_books_list.count() == 1


def test_reimport_backup_does_not_duplicate(main_window, qtbot, tmp_path):
    _seed_window(main_window, tmp_path)
    target = tmp_path / "backup.zip"
    main_window.export_backup(target)

    other = _fresh_window(qtbot, tmp_path, "other")
    other.import_backup(target)
    summary = other.import_backup(target)

    assert (summary.books_added, summary.books_updated) == (0, 1)
    assert summary.annotations_added == 0
    assert len(other.library_books()) == 1
    assert len(AnnotationStore(other._config.annotations_path).all()) == 1


def test_import_backup_rejects_foreign_zip(main_window, tmp_path):
    fake = tmp_path / "fake.zip"
    fake.write_text("не архив резервной копии", encoding="utf-8")

    with pytest.raises(BackupError):
        main_window.import_backup(fake)
    assert main_window.library_books() == []


def test_backup_dialogs_round_trip(main_window, qtbot, tmp_path, monkeypatch):
    _seed_window(main_window, tmp_path)
    target = tmp_path / "backup.zip"
    shown = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        staticmethod(lambda _parent, _title, text: shown.append(text)),
    )
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *a, **k: (str(target), "")),
    )

    summary = main_window.open_export_backup_dialog()

    assert summary is not None and target.is_file()
    assert shown and "книг: 1" in shown[-1]

    fresh = _fresh_window(qtbot, tmp_path, "dialog")
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        staticmethod(lambda *a, **k: (str(target), "")),
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes),
    )

    imported = fresh.open_import_backup_dialog()

    assert imported is not None
    assert (imported.books_added, imported.annotations_added) == (1, 1)
    assert "Добавлено книг: 1" in shown[-1]
    assert len(fresh.library_books()) == 1


# --- #28 meta_plus: журнал, мета конфига, откат обложек ----------------------


def test_meta_plus_round_trip_sessions_bookmarks_goal(
    main_window, qtbot, tmp_path
):
    from book_analyzer.core import ReadingSegment, ReadingSession

    book_path, book_id = _seed_window(main_window, tmp_path)
    main_window._config.save_bookmark(str(book_path), 0, 0.25)
    main_window._config.set("reading_goal_minutes", 33)
    seg = ReadingSegment(
        chapter_index=0,
        started_at="2026-12-20T10:00:00+03:00",
        ended_at="2026-12-20T10:30:00+03:00",
        word_from=0,
        word_to=100,
    )
    main_window._reading_store.append_session(
        ReadingSession(
            id="sess-meta-1",
            book_id=book_id,
            path=str(book_path),
            title="Электронная Книга",
            started_at=seg.started_at,
            ended_at=seg.ended_at,
            book_words=1000,
            chapter_count=1,
            segments=(seg,),
            author="Электронный Автор",
        )
    )
    target = tmp_path / "meta.zip"
    summary = main_window.export_backup(target)
    assert summary.sessions == 1

    other = _fresh_window(qtbot, tmp_path, "other2")
    imported = other.import_backup(target)
    assert imported.sessions_added == 1
    sessions = other._reading_store.list_sessions()
    assert [s.id for s in sessions] == ["sess-meta-1"]
    assert sessions[0].author == "Электронный Автор"
    # Закладка и цель чтения дополнились из архива.
    assert other._config.get_bookmark(str(book_path)) is not None
    assert other._config.get("reading_goal_minutes") == 33

    # Повторный импорт сессий не дублирует.
    again = other.import_backup(target)
    assert again.sessions_added == 0
    assert len(other._reading_store.list_sessions()) == 1


def test_import_rollback_removes_new_covers_on_library_save_failure(
    main_window, qtbot, tmp_path, monkeypatch
):
    _book_path, _book_id = _seed_window(main_window, tmp_path)
    target = tmp_path / "backup.zip"
    main_window.export_backup(target)

    other = _fresh_window(qtbot, tmp_path, "other3")

    def failing_save() -> bool:
        other._library.last_save_error = "диск переполнен"
        return False

    monkeypatch.setattr(other._library, "save", failing_save)
    summary = other.import_backup(target)

    assert summary.books_added == 0 and summary.covers_written == 0
    assert any("отменён" in warning for warning in summary.warnings)
    assert other.library_books() == []  # библиотека откачена перечитыванием
    covers_dir = other._library.covers_dir
    remaining = list(covers_dir.iterdir()) if covers_dir.is_dir() else []
    assert remaining == []  # обложки-сироты убраны
    assert AnnotationStore(other._config.annotations_path).all() == []
