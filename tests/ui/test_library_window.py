"""Библиотека на домашней странице: карточки, обложки, поиск, удаление."""

from pathlib import Path

from epub_sample import make_epub_bytes, xhtml
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QPixmap

from book_analyzer.ui.main_window import MainWindow

TXT_ONE = "Мастер и Маргарита\nГлава 1\nОн шёл молча.\nГлава 2\nОна ждала."
TXT_TWO = "Тихий Дон\nГлава 1\nДон течёт.\nГлава 2\nКазаки."


def _jpeg_bytes() -> bytes:
    pixmap = QPixmap(30, 40)
    pixmap.fill(QColor("#336699"))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert pixmap.save(buffer, "JPG")
    return bytes(buffer.data())


def _write_epub(path: Path) -> Path:
    path.write_bytes(
        make_epub_bytes(
            {"ch1.xhtml": xhtml("<h1>Глава 1</h1><p>Текст электронной книги.</p>")},
            title="Электронная Книга",
            author="Электронный Автор",
            cover=("cover.jpg", _jpeg_bytes(), "image/jpeg"),
        )
    )
    return path


def test_load_txt_adds_library_card(main_window, tmp_path):
    book = tmp_path / "master.txt"
    book.write_text(TXT_ONE, encoding="utf-8")

    assert main_window.load_book(book) is True

    records = main_window.library_books()
    assert len(records) == 1
    assert records[0].title == "Мастер и Маргарита"
    assert records[0].format == "txt"
    assert records[0].chapters == 3  # титульная секция + Глава 1 + Глава 2
    assert records[0].book_id
    item = main_window.recent_books_list.item(0)
    assert item.text().splitlines()[0].startswith("Мастер")
    assert not item.icon().isNull()
    assert main_window.recent_book_paths()[0] == str(book)


def test_load_epub_shows_cover_and_metadata(main_window, tmp_path):
    book = _write_epub(tmp_path / "ebook.epub")

    assert main_window.load_book(book) is True

    record = main_window.library_books()[0]
    assert record.title == "Электронная Книга"
    assert record.author == "Электронный Автор"
    assert record.format == "epub"
    assert record.cover.endswith(".jpg")
    assert (tmp_path.parent / "covers" / record.cover).exists() or (
        main_window._library.covers_dir / record.cover
    ).is_file()
    item = main_window.recent_books_list.item(0)
    # Текст карточки может обрезаться эллипсом под ширину ячейки — проверяем начало.
    assert item.text().splitlines()[0].startswith("Электронн")
    assert item.text().splitlines()[1].startswith("Электронн")
    pixmap = main_window._cover_pixmap(record)
    assert pixmap is not None and not pixmap.isNull()


def test_library_search_filter_and_sort(main_window, tmp_path):
    one = tmp_path / "one.txt"
    one.write_text(TXT_ONE, encoding="utf-8")
    two = tmp_path / "two.txt"
    two.write_text(TXT_TWO, encoding="utf-8")
    assert main_window.load_book(one) is True
    assert main_window.load_book(two) is True
    assert main_window.recent_books_list.count() == 2

    main_window.library_search_edit.setText("тихий")
    assert main_window.recent_books_list.count() == 1
    assert "Тихий Дон" in main_window.recent_books_list.item(0).text()

    main_window.library_search_edit.clear()
    assert main_window.recent_books_list.count() == 2
    # Сортировка по названию: «Мастер…» раньше «Тихий…» (М < Т).
    index = main_window.library_sort_combo.findData("title")
    main_window.library_sort_combo.setCurrentIndex(index)
    assert "Мастер" in main_window.recent_books_list.item(0).text()


def test_remove_from_library_keeps_book_file(main_window, config, tmp_path):
    book = _write_epub(tmp_path / "ebook.epub")
    assert main_window.load_book(book) is True
    record = main_window.library_books()[0]
    cover_file = main_window._library.covers_dir / record.cover
    assert cover_file.is_file()

    assert main_window.remove_from_library(book) is True

    assert main_window.library_books() == []
    assert main_window.recent_books_list.count() == 0
    assert config.get("recent_books") == []
    assert config.get("last_book") is None
    assert not cover_file.exists()
    assert book.is_file()  # удаление из библиотеки — не удаление с диска


def test_missing_book_file_marked_in_library(main_window, tmp_path):
    book = tmp_path / "gone.txt"
    book.write_text(TXT_ONE, encoding="utf-8")
    assert main_window.load_book(book) is True
    book.unlink()

    main_window._refresh_recent_books()

    assert "файл не найден" in main_window.recent_books_list.item(0).text()


def test_library_item_shows_progress_percent(main_window, config, tmp_path):
    book = tmp_path / "book.txt"
    book.write_text(TXT_ONE, encoding="utf-8")
    assert main_window.load_book(book) is True

    config.save_bookmark(str(book), 0, 0.5)
    main_window._refresh_recent_books()

    # 3 секции (с титульной): глава 1, доля 0.5 -> (0 + 0.5)/3 ≈ 17%.
    assert "глава 1 из 3 · 17%" in main_window.recent_books_list.item(0).text()


def test_library_seeded_from_recent_books_on_start(qtbot, config, tmp_path):
    first = tmp_path / "first.txt"
    first.write_text(TXT_ONE, encoding="utf-8")
    second = _write_epub(tmp_path / "second.epub")
    config.set_many({"recent_books": [str(first), str(second)]})

    window = MainWindow(config)
    qtbot.addWidget(window)
    window.show()

    records = window.library_books()
    assert [r.path for r in records] == [str(first), str(second)]  # порядок недавних
    assert records[0].title == "Мастер и Маргарита"
    assert records[1].format == "epub"
    assert records[1].cover.endswith(".jpg")
    assert window.recent_books_list.count() == 2


def _make_import_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "МояПапка"
    folder.mkdir()
    (folder / "one.txt").write_text(TXT_ONE, encoding="utf-8")
    nested = folder / "вложенная"
    nested.mkdir()
    (nested / "two.txt").write_text(TXT_TWO, encoding="utf-8")
    _write_epub(folder / "three.epub")
    (folder / "readme.md").write_text("не книга", encoding="utf-8")
    (folder / "broken.epub").write_bytes(b"PK\x03\x04not a real zip")
    return folder


def test_import_folder_adds_books_with_collection(main_window, tmp_path):
    folder = _make_import_folder(tmp_path)

    summary = main_window.import_books_from_folder(folder)

    assert summary.added == 3
    assert summary.updated == 0
    assert len(summary.errors) == 1  # broken.epub — не архив
    records = main_window.library_books()
    assert len(records) == 3
    assert {r.collection for r in records} == {"МояПапка"}
    assert {r.format for r in records} == {"txt", "epub"}
    # Открытая книга импортом не меняется: ничего не загружали — читалки нет.
    assert main_window.filepath is None


def test_import_folder_twice_updates_instead_of_duplicating(main_window, tmp_path):
    folder = _make_import_folder(tmp_path)
    main_window.import_books_from_folder(folder)

    summary = main_window.import_books_from_folder(folder)

    assert summary.added == 0
    assert summary.updated == 3
    assert len(main_window.library_books()) == 3


def test_import_empty_folder_is_noop(main_window, tmp_path):
    empty = tmp_path / "пустая"
    empty.mkdir()

    summary = main_window.import_books_from_folder(empty)

    assert summary.total == 0 and summary.errors == ()
    assert main_window.library_books() == []


def test_collection_assign_filter_and_clear(main_window, tmp_path):
    one = tmp_path / "one.txt"
    one.write_text(TXT_ONE, encoding="utf-8")
    two = tmp_path / "two.txt"
    two.write_text(TXT_TWO, encoding="utf-8")
    assert main_window.load_book(one) is True
    assert main_window.load_book(two) is True

    assert main_window.assign_collection(one, "Классика") is True
    # Комбо фильтра подхватило коллекцию; выбор её показывает одну книгу.
    index = main_window.library_collection_combo.findData("Классика")
    assert index >= 0
    main_window.library_collection_combo.setCurrentIndex(index)
    assert main_window.recent_books_list.count() == 1
    assert "Мастер" in main_window.recent_books_list.item(0).text()

    # Обычное открытие книги коллекцию не сбрасывает.
    assert main_window.load_book(one) is True
    record = main_window._library.find_by_path(one)
    assert record.collection == "Классика"

    # Сброс — обратно во «все коллекции».
    assert main_window.assign_collection(one, "") is True
    main_window.library_collection_combo.setCurrentIndex(0)
    assert main_window.recent_books_list.count() == 2


# --- #16: поиск по заметкам/журналу, перепривязка, генерируемая обложка ----


def test_library_search_matches_annotations_and_reading_log(main_window, tmp_path):
    from book_analyzer.annotations_store import AnnotationStore
    from book_analyzer.core.annotations import Annotation
    from book_analyzer.core.reading import ReadingSession
    from book_analyzer.reading_store import ReadingStore

    one = tmp_path / "one.txt"
    one.write_text(TXT_ONE, encoding="utf-8")
    two = tmp_path / "two.txt"
    two.write_text(TXT_TWO, encoding="utf-8")
    assert main_window.load_book(one) is True
    assert main_window.load_book(two) is True
    by_title = {r.title: r for r in main_window.library_books()}
    one_id = by_title["Мастер и Маргарита"].book_id
    two_id = by_title["Тихий Дон"].book_id

    store = AnnotationStore(main_window._config.annotations_path)
    store.add(
        Annotation(
            book_id=one_id,
            book_path=str(one),
            chapter_index=1,
            quote="уникальнаяцитатаxyz",
            note="секретнаязаметкаabc",
        )
    )
    # Журнал: название сессии второй книги, которого нет в её метаданных
    # как отдельного поля — поиск находит по журналу чтения.
    reading = ReadingStore(main_window._config.reading_log_path)
    reading.append_session(
        ReadingSession(
            id="s-search-1",
            book_id=two_id,
            path=str(two),
            title="журнальное-название-two",
            started_at="2026-01-01T10:00:00+00:00",
            ended_at="2026-01-01T10:10:00+00:00",
            book_words=100,
            chapter_count=2,
            segments=(),
        )
    )

    main_window.library_search_edit.setText("секретнаязаметкаabc")
    assert main_window.recent_books_list.count() == 1
    assert "Мастер" in main_window.recent_books_list.item(0).text()

    main_window.library_search_edit.setText("уникальнаяцитатаxyz")
    assert main_window.recent_books_list.count() == 1

    main_window.library_search_edit.setText("журнальное-название-two")
    assert main_window.recent_books_list.count() == 1
    assert "Тихий" in main_window.recent_books_list.item(0).text()


def test_relink_missing_book_by_moved_file(main_window, tmp_path, monkeypatch):
    book = tmp_path / "book.txt"
    book.write_text(TXT_ONE, encoding="utf-8")
    assert main_window.load_book(book) is True
    record = main_window.library_books()[0]
    assert record.collection == ""

    moved_dir = tmp_path / "moved"
    moved_dir.mkdir()
    moved = moved_dir / "renamed.txt"
    book.rename(moved)
    main_window._refresh_recent_books()

    item = main_window.recent_books_list.item(0)
    assert "файл не найден" in item.text()

    assert main_window.relink_missing_book(record, moved) is True
    updated = main_window.library_books()[0]
    assert updated.book_id == record.book_id
    assert updated.title == record.title
    assert updated.path == str(moved)
    assert "файл не найден" not in main_window.recent_books_list.item(0).text()

    # Файл с другим содержимым перепривязку отклоняет.
    other = tmp_path / "other.txt"
    other.write_text(TXT_TWO, encoding="utf-8")
    assert main_window.relink_missing_book(updated, other) is False
    assert main_window.library_books()[0].path == str(moved)


def test_auto_relink_searches_known_folders(main_window, tmp_path):
    # Книга жила в папке A, переехала в подпапку A/sub: известная папка
    # A находится из соседних записей библиотеки.
    home_dir = tmp_path / "library"
    home_dir.mkdir()
    book = home_dir / "book.txt"
    book.write_text(TXT_ONE, encoding="utf-8")
    assert main_window.load_book(book) is True
    record = main_window.library_books()[0]

    sub = home_dir / "sub"
    sub.mkdir()
    moved = sub / "book2.txt"
    book.rename(moved)

    assert main_window._find_and_relink_missing(record) is True
    assert main_window.library_books()[0].path == str(moved)


def test_generated_cover_for_txt_without_cover(main_window, tmp_path):
    book = tmp_path / "master.txt"
    book.write_text(TXT_ONE, encoding="utf-8")
    assert main_window.load_book(book) is True
    record = main_window.library_books()[0]
    assert not record.cover  # у txt встроенной обложки нет

    pixmap = main_window._placeholder_cover(record)
    assert pixmap.width() == 96 and pixmap.height() == 136
    # Фон + белый текст/рамка: больше одного цвета и есть светлые пиксели.
    colors = pixmap.toImage().pixelColor
    fill = colors(48, 10)
    assert (fill.red(), fill.green(), fill.blue()) != (255, 255, 255)
    found_light = any(
        colors(x, y).red() > 240
        for x in range(96)
        for y in range(136)
        if (x, y) != (48, 10)
    )
    assert found_light  # название/рамка нарисованы белым
    icon = main_window.recent_books_list.item(0).icon()
    assert not icon.isNull()


def test_manual_reseed_adds_missing_recent_books(main_window, config, tmp_path):
    one = tmp_path / "one.txt"
    one.write_text(TXT_ONE, encoding="utf-8")
    assert main_window.load_book(one) is True
    assert len(main_window.library_books()) == 1

    two = tmp_path / "two.txt"
    two.write_text(TXT_TWO, encoding="utf-8")
    config.set_many({"recent_books": [str(one), str(two)]})

    added = main_window._seed_library_from_recent(force=True)
    assert added == 1
    titles = {r.title for r in main_window.library_books()}
    assert titles == {"Мастер и Маргарита", "Тихий Дон"}

    # Повторное пересидирование дублей не плодит и карточки не трогает.
    assert main_window._seed_library_from_recent(force=True) == 0
    assert len(main_window.library_books()) == 2
    # Кнопка на панели библиотеки подключена к тому же действию.
    assert main_window.library_reseed_button is not None
