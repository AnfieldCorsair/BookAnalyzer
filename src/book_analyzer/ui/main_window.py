# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Главное окно: загрузка книги, базовая статистика, переходы в окна."""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from book_analyzer import __version__
from book_analyzer.annotations_store import AnnotationStore, normalize_book_path
from book_analyzer.config import ConfigManager
from book_analyzer.core import (
    ANALYSIS_ALGORITHM_VERSION,
    BackupData,
    BackupError,
    BackupExportSummary,
    BackupImportSummary,
    BookRecord,
    Chapter,
    ImportSummary,
    LoadedBook,
    basic_stats,
    book_id_for_path,
    build_record,
    classify_text_name,
    extract_cover,
    extract_document_from_path,
    find_file_by_book_id,
    format_int,
    format_reading_time,
    iter_book_files,
    parse_fb2,
    read_backup_zip,
    read_book_full_detailed,
    split_chapters,
    write_backup_zip,
)
from book_analyzer.core.library import utc_now_iso
from book_analyzer.library_store import LibraryStore
from book_analyzer.reading_store import ReadingStore

logger = logging.getLogger(__name__)

# Цвета «корешков»-заглушек для книг без обложки (палитра тёмная, текст белый).
_PLACEHOLDER_COLORS = ("#5b7553", "#7a5c48", "#4f6d7a", "#6d5a7a", "#7a6a3f", "#54687f")

# Сколько окон аналитики держим в кэше (LRU): пересчёт вкладок дороже памяти.
MAX_CACHED_ANALYTICS = 3
from book_analyzer.ui.analytics_window import AnalyticsWindow
from book_analyzer.ui.book_properties_dialog import BookPropertiesDialog
from book_analyzer.ui.collection_manager import CollectionManagerDialog
from book_analyzer.ui.folder_search_window import FolderSearchWindow
from book_analyzer.ui.fonts import ensure_fonts_registered
from book_analyzer.ui.reader_window import ReaderWindow
from book_analyzer.ui.reading_stats_window import ReadingStatsWindow
from book_analyzer.ui.settings_dialog import SettingsDialog
from book_analyzer.ui.theme import get_stylesheet


class _FolderImportWorker(QObject):
    """Фоновый импорт папки: тот же ``import_books_from_folder`` в QThread.

    Прогресс — сигналом (индекс, всего, путь); отмена — ``threading.Event``
    вызывающего (кнопка «Отмена» прогресс-диалога). Библиотека пишется
    только воркером, UI в это время не трогается (refresh — по finished).
    """

    progress = Signal(int, int, str)
    finished = Signal(object)
    failed = Signal(str)  # непойманное исключение импорта: диалог вместо зависания (P1-7)

    def __init__(self, owner, folder, collection, nested) -> None:
        super().__init__()
        self._owner = owner
        self._folder = folder
        self._collection = collection
        self._nested = nested
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        self._cancelled.set()

    def run(self) -> None:
        try:
            summary = self._owner.import_books_from_folder(
                self._folder,
                collection=self._collection,
                nested=self._nested,
                progress=lambda done, total, path: self.progress.emit(
                    done, total, str(path)
                ),
                cancel_requested=self._cancelled.is_set,
                refresh_ui=False,
            )
        except Exception as exc:  # P1-7: иначе поток молча умирает с открытым диалогом
            logger.exception("Импорт папки упал в воркере")
            self.failed.emit(str(exc))
            return
        self.finished.emit(summary)


class MainWindow(QMainWindow):
    """Главное окно приложения (аналог legacy `BookAnalyzerApp`)."""

    def __init__(self, config: ConfigManager) -> None:
        super().__init__()
        self._config = config
        # На случай запуска минуя app.create_app (тесты, скриншоты).
        ensure_fonts_registered(config)
        self._text = ""
        self._filepath: str | None = None
        self._book_chapters: list[Chapter] | None = None
        self._book_chapter_spans: tuple[tuple[int, int], ...] | None = None
        self._book_title = ""
        self._book_author = ""
        self._book_format = ""
        self._reader_window: ReaderWindow | None = None
        self._analytics_window: AnalyticsWindow | None = None
        self._folder_search_window: FolderSearchWindow | None = None
        self._reading_stats_window: ReadingStatsWindow | None = None
        # Библиотека поверх недавних: метаданные по book_id + обложки;
        # старые recent_books/book_meta сидируются в стор один раз.
        self._library = LibraryStore(config.library_path, config.covers_dir)
        self._reading_store = ReadingStore(config.reading_log_path)
        self._library_seeded = False
        # Дебаунс поиска по библиотеке (perf #7): раньше _refresh_recent_books
        # (полная перестройка списка с иконками) запускалась на каждый символ.
        self._library_search_timer = QTimer(self)
        self._library_search_timer.setSingleShot(True)
        self._library_search_timer.setInterval(150)
        self._library_search_timer.timeout.connect(self._refresh_recent_books)
        # Кэш is_file по путям книг (TTL): серый цвет «файл пропал» не стоит
        # stat() на каждую книгу на каждую перерисовку списка.
        self._path_exists_cache: dict[str, tuple[float, bool]] = {}
        self._cover_pixmaps: dict[str, QPixmap | None] = {}
        self._placeholder_pixmaps: dict[str, QPixmap] = {}
        # Индекс поиска по библиотеке (заметки + журнал чтения): подпись
        # файлов-источников и собранные haystack'и по book_id/пути.
        self._search_index_sig: tuple | None = None
        self._search_extra_haystacks: dict[str, str] = {}
        # Кэш закрытой аналитики для той же книги: вкладки уже посчитаны,
        # пересчитывать с нуля при каждом открытии не нужно.
        self._analytics_cache: OrderedDict[tuple, AnalyticsWindow] = OrderedDict()

        self.setObjectName("mainWindow")
        self.setWindowTitle(f"Анализатор текста — BookAnalyzer {__version__}")
        self.resize(980, 720)
        self._build_ui()
        self.apply_theme()
        self._refresh_recent_books()
        self._schedule_restore_last_book()

    # --- UI ------------------------------------------------------------------

    def _build_ui(self) -> None:
        """Одно окно — стек страниц: домашняя (файл/недавние/статистика) и читалка."""
        self._stack = QStackedWidget()
        self._stack.setObjectName("mainStack")
        self.home_page = self._build_home_page()
        self._stack.addWidget(self.home_page)
        self.setCentralWidget(self._stack)
        self.statusBar().showMessage("Загрузите книгу (.txt или .epub), чтобы начать")

    def _build_home_page(self) -> QWidget:
        central = QWidget()
        central.setObjectName("homePage")
        layout = QVBoxLayout(central)

        top = QHBoxLayout()
        top.addStretch()
        self.backup_export_button = QPushButton("Экспорт бэкапа…")
        self.backup_export_button.setObjectName("backupExportButton")
        self.backup_export_button.setToolTip(
            "Сохранить одним ZIP-архивом библиотеку, заметки и обложки"
        )
        self.backup_export_button.clicked.connect(self.open_export_backup_dialog)
        top.addWidget(self.backup_export_button)
        self.backup_import_button = QPushButton("Импорт бэкапа…")
        self.backup_import_button.setObjectName("backupImportButton")
        self.backup_import_button.setToolTip(
            "Добавить в библиотеку данные из ранее сохранённой резервной копии"
        )
        self.backup_import_button.clicked.connect(self.open_import_backup_dialog)
        top.addWidget(self.backup_import_button)
        self.settings_button = QPushButton("Настройки")
        self.settings_button.setObjectName("settingsButton")
        self.settings_button.clicked.connect(self.open_settings)
        top.addWidget(self.settings_button)
        layout.addLayout(top)

        file_group = QGroupBox("Файл")
        file_layout = QHBoxLayout(file_group)
        self.open_button = QPushButton("Загрузить книгу")
        self.open_button.setObjectName("openFileButton")
        self.open_button.clicked.connect(self.open_file_dialog)
        file_layout.addWidget(self.open_button)
        self.filename_label = QLabel("Файл не выбран")
        self.filename_label.setObjectName("fileNameLabel")
        file_layout.addWidget(self.filename_label)
        layout.addWidget(file_group)

        library_group = QGroupBox("Библиотека (двойной клик — открыть)")
        library_layout = QVBoxLayout(library_group)
        library_controls = QHBoxLayout()
        self.library_search_edit = QLineEdit()
        self.library_search_edit.setObjectName("librarySearchEdit")
        self.library_search_edit.setPlaceholderText(
            "Поиск по названию, автору, пути, заметкам…"
        )
        self.library_search_edit.textChanged.connect(
            lambda _text: self._library_search_timer.start()
        )
        library_controls.addWidget(self.library_search_edit)
        self.library_collection_combo = QComboBox()
        self.library_collection_combo.setObjectName("libraryCollectionCombo")
        self.library_collection_combo.setToolTip("Фильтр по коллекции книг")
        self.library_collection_combo.addItem("Все коллекции", None)
        self.library_collection_combo.currentIndexChanged.connect(
            lambda _index: self._refresh_recent_books()
        )
        library_controls.addWidget(self.library_collection_combo)
        self.library_sort_combo = QComboBox()
        self.library_sort_combo.setObjectName("librarySortCombo")
        for caption, order in (
            ("Сначала недавние", "recent"),
            ("По названию", "title"),
            ("По автору", "author"),
        ):
            self.library_sort_combo.addItem(caption, order)
        self.library_sort_combo.currentIndexChanged.connect(
            lambda _index: self._refresh_recent_books()
        )
        library_controls.addWidget(self.library_sort_combo)
        self.library_collections_button = QPushButton("Коллекции…")
        self.library_collections_button.setObjectName("libraryCollectionsButton")
        self.library_collections_button.setToolTip(
            "Переименовать, слить, удалить коллекции и назначить книги пакетно"
        )
        self.library_collections_button.clicked.connect(self.open_collection_manager)
        library_controls.addWidget(self.library_collections_button)
        self.library_import_button = QPushButton("Импорт папки…")
        self.library_import_button.setObjectName("libraryImportButton")
        self.library_import_button.setToolTip(
            "Добавить в библиотеку все книги и документы "
            "(.txt/.epub/.fb2/.md/.html/.docx/.odt/.rtf) из папки с подпапками"
        )
        self.library_import_button.clicked.connect(self.open_import_folder_dialog)
        library_controls.addWidget(self.library_import_button)
        self.folder_search_button = QPushButton("Поиск по папке…")
        self.folder_search_button.setObjectName("folderSearchButton")
        self.folder_search_button.setToolTip(
            "Найти текст во всех файлах папки (.txt/.md/.html/.docx/.odt/.rtf/.epub/.fb2)"
        )
        self.folder_search_button.clicked.connect(self.open_folder_search)
        library_controls.addWidget(self.folder_search_button)
        self.reading_stats_button = QPushButton("Статистика чтения")
        self.reading_stats_button.setObjectName("readingStatsButton")
        self.reading_stats_button.setToolTip("Минуты чтения по дням, серии и книги")
        self.reading_stats_button.clicked.connect(self.open_reading_stats)
        library_controls.addWidget(self.reading_stats_button)
        self.library_reseed_button = QPushButton("Из недавних")
        self.library_reseed_button.setObjectName("libraryReseedButton")
        self.library_reseed_button.setToolTip(
            "Добавить в библиотеку книги из недавних, которых там ещё нет"
        )
        self.library_reseed_button.clicked.connect(self._on_reseed_library)
        library_controls.addWidget(self.library_reseed_button)
        library_layout.addLayout(library_controls)

        self.recent_books_list = QListWidget()
        self.recent_books_list.setObjectName("libraryList")
        self.recent_books_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.recent_books_list.setMovement(QListWidget.Movement.Static)
        self.recent_books_list.setWrapping(True)
        self.recent_books_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.recent_books_list.setIconSize(QSize(96, 136))
        self.recent_books_list.setGridSize(QSize(198, 238))
        self.recent_books_list.setMinimumHeight(238)
        self.recent_books_list.setMaximumHeight(238)
        self.recent_books_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self.recent_books_list.customContextMenuRequested.connect(
            self._on_library_context_menu
        )
        self.recent_books_list.itemDoubleClicked.connect(
            self._on_recent_double_clicked
        )
        library_layout.addWidget(self.recent_books_list)
        self.library_empty_label = QLabel("Библиотека пуста — загрузите книгу")
        self.library_empty_label.setObjectName("libraryEmptyLabel")
        self.library_empty_label.setVisible(False)
        library_layout.addWidget(self.library_empty_label)
        layout.addWidget(library_group)

        stats_group = QGroupBox("Статистика")
        stats_layout = QVBoxLayout(stats_group)
        self.stat_labels: dict[str, QLabel] = {}
        for key, caption, object_name in [
            ("chars", "Символов:", "statChars"),
            ("words", "Слов:", "statWords"),
            ("pages_a4", "Листов A4:", "statPagesA4"),
            ("pages_a5", "Листов A5:", "statPagesA5"),
            ("time", "Время чтения:", "statTime"),
        ]:
            row = QHBoxLayout()
            row.addWidget(QLabel(caption))
            row.addStretch()
            value = QLabel("---")
            value.setObjectName(object_name)
            row.addWidget(value)
            stats_layout.addLayout(row)
            self.stat_labels[key] = value
        layout.addWidget(stats_group)
        layout.addStretch()

        self.analytics_button = QPushButton("Лаборатория текста")
        self.analytics_button.setObjectName("analyticsButton")
        self.analytics_button.clicked.connect(self.open_analytics)
        layout.addWidget(self.analytics_button)

        self.reader_button = QPushButton("Читать с начала")
        self.reader_button.setObjectName("readerButton")
        self.reader_button.setProperty("primary", True)
        self.reader_button.clicked.connect(self.open_reader)
        layout.addWidget(self.reader_button)

        self.continue_button = QPushButton("Продолжить с закладки")
        self.continue_button.setObjectName("continueBookmarkButton")
        self.continue_button.clicked.connect(self.open_bookmark)
        self.continue_button.setVisible(False)
        layout.addWidget(self.continue_button)
        return central

    # --- Тема ------------------------------------------------------------------

    def apply_theme(self) -> None:
        theme = str(self._config.get("current_theme") or "Dark")
        self.setStyleSheet(get_stylesheet(theme))

    # --- Загрузка и статистика ---------------------------------------------------

    def open_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Открыть книгу", "", "Книги (*.txt *.epub *.fb2 *.fb2.zip)"
        )
        if path:
            self.load_book(path)

    def load_book(self, path: str | Path) -> bool:
        """Загрузить книгу с диска (.txt/.epub); False при ошибке чтения."""
        try:
            loaded = read_book_full_detailed(path)
        except Exception as exc:  # noqa: BLE001 -legacy показывал текст ошибки
            QMessageBox.critical(self, "Ошибка", str(exc))
            return False
        self.load_text(loaded.text, str(path), chapters=loaded.chapters, loaded=loaded)
        return True

    def load_extracted_document(self, path: str | Path) -> bool:
        """Открыть текстовый документ (.md/.html/.docx/.odt/.rtf) в читалке.

        Текст извлечён ядром поиска (``core.extract``); главы — если
        формат их даёт (Markdown-заголовки), иначе читалка нарежет по
        ключевому слову. В библиотеку заносится с настоящим форматом.
        """
        try:
            doc = extract_document_from_path(path)
            size_bytes = Path(path).stat().st_size
        except Exception as exc:  # noqa: BLE001 - как load_book: текст ошибки пользователю
            QMessageBox.critical(self, "Ошибка", str(exc))
            return False
        chapters = list(doc.chapters) if doc.chapters else None
        loaded = LoadedBook(
            text=doc.text,
            chapters=chapters,
            book_id=book_id_for_path(path),
            format=doc.format,
            title=doc.title,
            author=doc.author,
            cover=None,
            size_bytes=size_bytes,
        )
        self.load_text(doc.text, str(path), chapters=chapters, loaded=loaded)
        return True

    def load_text(
        self,
        text: str,
        filepath: str | None = None,
        record_recent: bool = True,
        chapters: list[Chapter] | None = None,
        *,
        loaded: LoadedBook | None = None,
        record_library: bool = True,
    ) -> None:
        """Установить текст книги (для тестовой загрузки без диалога файла)."""
        self._text = text
        self._filepath = filepath
        self._book_title = loaded.title if loaded is not None else ""
        self._book_author = loaded.author if loaded is not None else ""
        self._book_format = loaded.format if loaded is not None else ""
        self._book_chapters = list(chapters) if chapters else None
        self._book_chapter_spans = (
            loaded.chapter_spans
            if loaded is not None
            and loaded.chapter_spans
            and chapters is not None
            and len(loaded.chapter_spans) == len(chapters)
            else None
        )
        self.filename_label.setText(
            Path(filepath).name if filepath else "Файл не выбран"
        )
        stats = basic_stats(text)
        self.stat_labels["chars"].setText(format_int(stats.chars))
        self.stat_labels["words"].setText(format_int(stats.words))
        self.stat_labels["pages_a4"].setText(str(stats.pages_a4))
        self.stat_labels["pages_a5"].setText(str(stats.pages_a5))
        self.stat_labels["time"].setText(format_reading_time(stats.reading_minutes))
        self._refresh_bookmark_button()
        if filepath:
            self.statusBar().showMessage(f"Загружено: {Path(filepath).name}")
            chapter_options = self._config.chapter_options()
            keyword = chapter_options["keyword"]
            toc_mode = chapter_options["mode"]
            toc_pattern = chapter_options["pattern"]
            chapters_count = (
                len(self._book_chapters)
                if self._book_chapters
                else len(split_chapters(text, keyword, mode=toc_mode, pattern=toc_pattern))
            )
            if record_recent:
                self._record_recent_book(
                    filepath, chapters=chapters_count, words=stats.words
                )
            if record_library:
                self._upsert_library_book(
                    filepath,
                    text=text,
                    words=stats.words,
                    chapters_count=chapters_count,
                    loaded=loaded,
                )

    def _refresh_bookmark_button(self) -> None:
        has_bookmark = bool(
            self._filepath and self._config.get_bookmark(self._filepath)
        )
        self.continue_button.setVisible(has_bookmark)

    # --- Недавние книги и автопродолжение ---------------------------------------

    def _record_recent_book(
        self, filepath: str, chapters: int | None = None, words: int | None = None
    ) -> None:
        recent = self._config.get("recent_books")
        paths = [p for p in recent if isinstance(p, str) and p != filepath] if isinstance(recent, list) else []
        paths.insert(0, filepath)
        values: dict[str, object] = {
            "recent_books": paths[:10],
            "last_book": filepath,
        }
        if chapters is not None:
            meta = self._config.get("book_meta")
            book_meta = dict(meta) if isinstance(meta, dict) else {}
            book_meta[filepath] = {"chapters": chapters, "words": words}
            values["book_meta"] = book_meta
        self._config.set_many(values)
        self._refresh_recent_books()

    # --- Библиотека ------------------------------------------------------------

    @staticmethod
    def _load_book_detailed(path: str | Path) -> LoadedBook:
        """Подробное чтение любого поддерживаемого формата для библиотеки.

        Книги (.txt/.epub/.fb2) — ``read_book_full_detailed``; остальные
        документы (.md/.html/.docx/.odt/.rtf) — извлечённый текст как
        неструктурированная книга (главы — если экстрактор их нашёл).
        """
        fmt = classify_text_name(Path(path).name)
        if fmt is not None and fmt not in ("txt", "epub", "fb2"):
            doc = extract_document_from_path(path)
            return LoadedBook(
                text=doc.text,
                chapters=list(doc.chapters) if doc.chapters else None,
                book_id=book_id_for_path(path),
                format=doc.format,
                title=doc.title,
                author=doc.author,
                size_bytes=Path(path).stat().st_size,
            )
        return read_book_full_detailed(path)


    def _seed_library_from_recent(self, *, force: bool = False) -> int:
        """Перенести недавние книги (``recent_books``) в библиотеку.

        Автоматически — один раз и только при пустом сторе. Вручную
        (``force=True``, кнопка «Из недавних») — дополнить библиотеку
        книгами из недавних, которых там ещё нет (по ``book_id``/пути),
        существующие карточки не трогая. Книги читаются подробно
        (метаданные + обложка из того же чтения), отсутствующие файлы
        пропускаются. Порядок недавних сохраняется штампами открытия.
        Возвращает число добавленных книг.
        """
        if self._library_seeded and not force:
            return 0
        self._library_seeded = True
        if self._library.list_books() and not force:
            return 0
        recent = self._config.get("recent_books")
        if not isinstance(recent, list):
            return 0
        chapter_options = self._config.chapter_options()
        keyword = chapter_options["keyword"]
        toc_mode = chapter_options["mode"]
        toc_pattern = chapter_options["pattern"]
        base = datetime.now(timezone.utc)
        seeded = 0
        changed = False
        for path in recent:
            if not isinstance(path, str) or not Path(path).is_file():
                continue
            try:
                loaded = self._load_book_detailed(path)
            except Exception as exc:  # noqa: BLE001 - одна битая книга не блокирует остальных
                logger.warning("Не удалось сидировать книгу %s в библиотеку: %s", path, exc)
                continue
            if force and (
                (loaded.book_id and self._library.get(loaded.book_id))
                or self._library.find_by_path(path) is not None
            ):
                continue  # уже в библиотеке: карточку не обновляем и не дублируем
            chapters_count = (
                len(loaded.chapters)
                if loaded.chapters
                else len(split_chapters(loaded.text, keyword, mode=toc_mode, pattern=toc_pattern))
            )
            record = build_record(
                book_id=loaded.book_id,
                path=path,
                title=loaded.title,
                author=loaded.author,
                format=loaded.format,
                chapters=chapters_count,
                words=basic_stats(loaded.text).words,
                size_bytes=loaded.size_bytes,
                text=loaded.text,
                now=utc_now_iso(base - timedelta(minutes=seeded)),
            )
            self._library.upsert(record, cover_data=loaded.cover, save=False)
            seeded += 1
            changed = True
        if changed:
            self._library.save()
        return seeded

    def _on_reseed_library(self) -> None:
        """Ручное пересидирование: дополнить библиотеку книгами из недавних."""
        added = self._seed_library_from_recent(force=True)
        self._refresh_recent_books()
        self.statusBar().showMessage(
            f"В библиотеку добавлено книг из недавних: {added}", 5000
        )

    def _upsert_library_book(
        self,
        filepath: str,
        *,
        text: str,
        words: int,
        chapters_count: int,
        loaded: LoadedBook | None,
    ) -> None:
        """Занести/обновить книгу в библиотеке (best effort, UI не роняем)."""
        try:
            if loaded is not None:
                book_id = loaded.book_id
                title, author, fmt = loaded.title, loaded.author, loaded.format
                size_bytes = loaded.size_bytes
                cover_data = loaded.cover
            else:
                path = Path(filepath)
                if not path.is_file():
                    return  # тестовая загрузка несуществующего пути — не карточка
                book_id = book_id_for_path(path)
                if not book_id:
                    return
                title, author = "", ""
                suffix = path.suffix.casefold()
                if suffix == ".epub":
                    fmt = "epub"
                elif suffix == ".fb2" or path.name.casefold().endswith(".fb2.zip"):
                    fmt = "fb2"
                else:
                    fmt = "txt"
                try:
                    size_bytes = path.stat().st_size
                except OSError:
                    size_bytes = 0
                cover_data = None
                if fmt in ("epub", "fb2"):
                    try:
                        raw = path.read_bytes()
                        cover_data = (
                            extract_cover(raw) if fmt == "epub" else parse_fb2(raw).cover
                        )
                    except Exception:  # noqa: BLE001 - обложка не должна ломать загрузку
                        cover_data = None
            record = build_record(
                book_id=book_id,
                path=filepath,
                title=title,
                author=author,
                format=fmt,
                chapters=chapters_count,
                words=words,
                size_bytes=size_bytes,
                text=text,
            )
            merged = self._library.upsert(record, cover_data=cover_data)
            self._cover_pixmaps.pop(merged.cover, None)
            self._cover_pixmaps.pop(merged.custom_cover, None)
            self._placeholder_pixmaps.pop(merged.book_id, None)
            if self._library.last_save_error:
                self.statusBar().showMessage(
                    f"Библиотека не сохранена: {self._library.last_save_error}", 8000
                )
        except Exception as exc:  # noqa: BLE001 - библиотека не должна мешать чтению
            logger.warning("Не удалось занести книгу в библиотеку: %s", exc)
            self.statusBar().showMessage(f"Библиотека: {exc}", 5000)
        self._refresh_recent_books()

    def remove_from_library(self, path: str | Path) -> bool:
        """Убрать книгу из библиотеки и недавних (файл и закладки не трогаем)."""
        record = self._library.find_by_path(path)
        keys = {str(path)}
        if record is not None:
            keys.add(record.path)
            self._library.remove(record.book_id)
            self._cover_pixmaps.pop(record.cover, None)
            self._cover_pixmaps.pop(record.custom_cover, None)
            self._placeholder_pixmaps.pop(record.book_id, None)
        recent = self._config.get("recent_books")
        remaining = (
            [p for p in recent if p not in keys] if isinstance(recent, list) else []
        )
        meta = self._config.get("book_meta")
        book_meta = (
            {k: v for k, v in meta.items() if k not in keys}
            if isinstance(meta, dict)
            else {}
        )
        values: dict[str, object] = {
            "recent_books": remaining,
            "book_meta": book_meta,
        }
        if str(self._config.get("last_book") or "") in keys:
            values["last_book"] = None
        self._config.set_many(values)
        self._refresh_recent_books()
        return record is not None

    def known_book_folders(self) -> list[Path]:
        """Папки известных книг: родительские папки библиотеки и недавних.

        Источник авто-перепривязки пропавших книг: если файл просто
        переехал в одну из этих папок (или подпапку), он находится по
        сохранённому ``book_id`` без ручного выбора.
        """
        folders: list[Path] = []
        seen: set[str] = set()
        records = self._library.list_books("recent")
        for path in [record.path for record in records] + list(
            self._config.get("recent_books") or []
        ):
            if not path:
                continue
            parent = Path(path).parent
            if str(parent) not in seen:
                seen.add(str(parent))
                folders.append(parent)
        install_dir = Path(__file__).resolve().parent.parent.parent
        if str(install_dir) not in seen:
            folders.append(install_dir)
        return folders

    def relink_missing_book(self, record: BookRecord, target: str | Path) -> bool:
        """Перепривязать карточку на новый файл, сохранив метаданные и обложку.

        Проверка по содержимому: хэш выбранного файла должен совпасть с
        сохранённым ``book_id`` (или у записи его ещё нет). Привязка —
        только путь: ``book_id``/обложка/коллекция/закладки остаются
        прежними (закладки и аннотации ключами не трогаем).
        """
        candidate = Path(target)
        if not candidate.is_file():
            return False
        if record.book_id and book_id_for_path(candidate) != record.book_id:
            return False
        updated = self._library.update_path(record.book_id, str(candidate))
        if updated is None:
            return False
        self._config.set_many(
            {"last_book": str(candidate)}
        )
        self._refresh_recent_books()
        return True

    def _find_and_relink_missing(self, record: BookRecord) -> bool:
        """Авто-подбор файла пропавшей книги по ``book_id`` в известных папках."""
        if not record.book_id:
            return False
        found = find_file_by_book_id(record.book_id, self.known_book_folders())
        if found is None:
            return False
        return self.relink_missing_book(record, found)

    def _on_relink_book(self, record: BookRecord) -> None:
        """Диалог перепривязки: авто-подбор по хэшу, иначе ручной выбор файла."""
        if self._find_and_relink_missing(record):
            self.statusBar().showMessage(
                f"Книга снова найдена: {record.display_title}", 5000
            )
            return
        start_dir = (
            str(Path(record.path).parent) if record.path else str(Path.home())
        )
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Найти файл книги",
            start_dir,
            "Книги (*.txt *.epub *.fb2 *.zip *.md *.html *.htm "
            "*.docx *.odt *.rtf);;Все файлы (*)",
        )
        if not path:
            return
        if self.relink_missing_book(record, path):
            self.statusBar().showMessage(
                f"Книга снова найдена: {record.display_title}", 5000
            )
        else:
            QMessageBox.warning(
                self,
                "Перепривязка книги",
                "Выбранный файл не совпадает с книгой в библиотеке "
                "(другой хэш содержимого). Книга осталась без файла.",
            )

    def _cover_pixmap(self, record: BookRecord) -> QPixmap | None:
        """Пиксмап показываемой обложки: своя (custom) поверх встроенной."""
        name = record.effective_cover
        if not name:
            return None
        path = self._library.custom_cover_path(record) or self._library.cover_path(record)
        return self._pixmap_for_cover_name(name, path)

    def _pixmap_for_cover_name(
        self, name: str, path: Path | None
    ) -> QPixmap | None:
        """Кэшированный пиксмап файла обложки (None — файла нет/битый)."""
        if not name:
            return None
        if name not in self._cover_pixmaps:
            pixmap = QPixmap(str(path)) if path else QPixmap()
            self._cover_pixmaps[name] = (
                None
                if pixmap.isNull()
                else pixmap.scaled(
                    96,
                    136,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        return self._cover_pixmaps[name]

    def _placeholder_cover(self, record: BookRecord) -> QPixmap:
        """Сгенерированная обложка карточки, кэш по ``book_id``.

        Рисование «корешка» (переносы текста, QPainter) на каждую карточку
        при каждой перерисовке библиотеки на тысячах записей — сотни мс;
        запись сбрасывается при смене метаданных (открытие книги, диалог
        свойств, импорт бэкапа, удаление).
        """
        cached = self._placeholder_pixmaps.get(record.book_id)
        if cached is not None:
            return cached
        pixmap = self._build_placeholder_cover(record)
        self._placeholder_pixmaps[record.book_id] = pixmap
        return pixmap

    def _build_placeholder_cover(self, record: BookRecord) -> QPixmap:
        """«Корешок» по метаданным: цвет — по хэшу книги, сверху автор (если
        есть), по центру название с переносом по ширине, снизу формат."""
        pixmap = QPixmap(96, 136)
        seed = sum((record.book_id or record.title).encode("utf-8", "ignore"))
        color = QColor(_PLACEHOLDER_COLORS[seed % len(_PLACEHOLDER_COLORS)])
        pixmap.fill(color)
        painter = QPainter(pixmap)
        try:
            # Тёмный корешок слева и тонкая рамка — как у книжного блока.
            painter.fillRect(0, 0, 7, 136, color.darker(140))
            painter.setPen(QColor("#ffffff"))
            painter.drawRect(10, 4, 81, 127)
            inner = pixmap.rect().adjusted(14, 6, -6, -6)
            # Автор сверху мелким шрифтом.
            author = record.display_author.strip()
            if author:
                font = QFont(painter.font())
                font.setPointSize(9)
                painter.setFont(font)
                metrics = QFontMetrics(font)
                painter.drawText(
                    inner.adjusted(0, 0, 0, -104),
                    Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter,
                    metrics.elidedText(
                        author, Qt.TextElideMode.ElideRight, inner.width()
                    ),
                )
                painter.drawLine(24, 24, 72, 24)
            # Название по центру с переносом по ширине.
            title = record.display_title.strip() or Path(record.path).stem
            size = 16 if len(title) <= 18 else 13 if len(title) <= 36 else 11
            font = QFont(painter.font())
            font.setPointSize(size)
            font.setBold(True)
            painter.setFont(font)
            metrics = QFontMetrics(font)
            lines: list[str] = []
            current = ""
            for word in title.split():
                candidate = f"{current} {word}".strip()
                if current and metrics.horizontalAdvance(candidate) > inner.width():
                    lines.append(current)
                    current = word
                else:
                    current = candidate
                if len(lines) >= 5:
                    break
            if current and len(lines) < 5:
                lines.append(current)
            text = "\n".join(lines)
            if len(lines) >= 5 and len(" ".join(title.split())) > len(text):
                text = text.rsplit("\n", 1)[0] + "…"
            painter.drawText(
                inner.adjusted(0, 18, 0, -18),
                Qt.AlignmentFlag.AlignCenter,
                text,
            )
            # Формат снизу.
            small = QFont(painter.font())
            small.setPointSize(9)
            small.setBold(False)
            painter.setFont(small)
            painter.drawText(
                inner,
                Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter,
                record.format.upper(),
            )
        finally:
            painter.end()
        return pixmap

    def _cover_icon(self, record: BookRecord) -> QIcon:
        pixmap = self._cover_pixmap(record)
        return QIcon(pixmap if pixmap is not None else self._placeholder_cover(record))

    def _elided(self, text: str, width: int = 182) -> str:
        font = self.recent_books_list.font()
        cached = getattr(self, "_elided_metrics", None)
        if cached is None or cached[0] != font:
            cached = (font, QFontMetrics(font))
            self._elided_metrics = cached
        return cached[1].elidedText(text, Qt.TextElideMode.ElideRight, width)

    def _library_item_text(self, record: BookRecord) -> str:
        lines = [self._elided(record.display_title or Path(record.path).name)]
        if record.display_author:
            lines.append(self._elided(record.display_author))
        bookmark = self._config.get_bookmark(record.path)
        if bookmark:
            try:
                chapter = int(bookmark.get("chapter", 0)) + 1
            except (TypeError, ValueError):
                chapter = 1
            progress = f"глава {chapter} из {record.chapters}" if record.chapters else f"глава {chapter}"
            if record.chapters:
                try:
                    yview = float(bookmark.get("yview", 0.0))
                except (TypeError, ValueError):
                    yview = 0.0
                percent = round((chapter - 1 + max(0.0, min(1.0, yview))) / record.chapters * 100)
                progress += f" · {max(0, min(100, percent))}%"
            lines.append(progress)
        meta_bits = [record.format.upper()]
        if record.chapters:
            meta_bits.append(f"глав: {record.chapters}")
        if record.words:
            meta_bits.append(f"слов: {format_int(record.words)}")
        lines.append(" · ".join(meta_bits))
        if not Path(record.path).is_file():
            lines.append("файл не найден")
        return "\n".join(lines)

    def _sync_collection_combo(self) -> str | None:
        """Пересобрать список коллекций в фильтре; вернуть выбранную (None — все)."""
        combo = getattr(self, "library_collection_combo", None)
        if combo is None:
            return None
        selected = combo.currentData()
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem("Все коллекции", None)
            for name in self._library.collections():
                combo.addItem(name, name)
            index = combo.findData(selected) if selected else 0
            combo.setCurrentIndex(max(index, 0))
        finally:
            combo.blockSignals(False)
        data = combo.currentData()
        return data if isinstance(data, str) else None

    # --- коллекции: операции стора с перестройкой сетки -----------------

    def rename_collection(self, old: str, new: str) -> int:
        """Переименовать коллекцию у всех книг; вернуть число книг."""
        changed = self._library.rename_collection(old, new)
        self._refresh_recent_books()
        return changed

    def merge_collections(self, source: str, target: str) -> int:
        """Слить коллекцию ``source`` в ``target``; вернуть число книг."""
        changed = self._library.merge_collection(source, target)
        self._refresh_recent_books()
        return changed

    def delete_collection(self, name: str) -> int:
        """Удалить коллекцию (книги остаются без коллекции)."""
        changed = self._library.delete_collection(name)
        self._refresh_recent_books()
        return changed

    def assign_collections(self, book_ids, collection: str) -> int:
        """Пакетно назначить коллекцию книгам по ``book_id``."""
        changed = self._library.set_collection_many(book_ids, collection)
        self._refresh_recent_books()
        return changed

    def open_collection_manager(self) -> CollectionManagerDialog:
        """Окно управления коллекциями поверх стора библиотеки."""
        dialog = CollectionManagerDialog(
            self._library, on_changed=self._refresh_recent_books, parent=self
        )
        dialog.exec()
        return dialog

    def assign_collection(self, path: str | Path, collection: str) -> bool:
        """Назначить коллекцию книге по пути (пустое имя — убрать коллекцию)."""
        record = self._library.find_by_path(path)
        if record is None:
            return False
        self._library.set_collection(record.book_id, collection)
        self._refresh_recent_books()
        return True

    def import_books_from_folder(
        self,
        folder: str | Path,
        *,
        collection: str | None = None,
        nested: bool = False,
        progress=None,
        cancel_requested=None,
        refresh_ui: bool = True,
    ) -> ImportSummary:
        """Импортировать все книги папки (рекурсивно) в библиотеку.

        Текущая открытая книга не меняется. Коллекция по умолчанию —
        имя папки; ``collection`` задаёт её явно (диалог перед импортом),
        ``nested=True`` добавляет относительный путь подпапок:
        «Папка/Подпапка» (файлы в корне — просто имя папки).
        Неизменные файлы (тот же ``book_id``, путь и размер уже в
        библиотеке) пропускаются по кэшу хэша без повторного чтения и
        считаются ``skipped``; смена коллекции у них применяется без
        чтения. ``progress(done, total, path)`` и ``cancel_requested()``
        обслуживают фоновый импорт в QThread; при ``refresh_ui=False``
        виджеты не трогаем (вызывающий поток — не UI).
        """
        folder_path = Path(folder)
        files = iter_book_files(folder_path)
        chapter_options = self._config.chapter_options()
        keyword = chapter_options["keyword"]
        toc_mode = chapter_options["mode"]
        toc_pattern = chapter_options["pattern"]
        base_collection = (
            folder_path.name if collection is None else collection.strip()
        )
        added = updated = skipped = 0
        errors: list[tuple[str, str]] = []
        recollect: dict[str, str] = {}
        cancelled = False
        total = len(files)
        for index, book_path in enumerate(files):
            if cancel_requested is not None and cancel_requested():
                cancelled = True
                break
            if progress is not None:
                progress(index, total, book_path)
            if nested:
                relative_parent = book_path.relative_to(folder_path).parent.parts
                file_collection = base_collection + (
                    "/" + "/".join(relative_parent) if relative_parent else ""
                )
            else:
                file_collection = base_collection
            try:
                size = book_path.stat().st_size
            except OSError:
                size = -1
            known_id = book_id_for_path(book_path)
            known = self._library.get(known_id) if known_id else None
            if (
                known is not None
                and normalize_book_path(known.path) == normalize_book_path(book_path)
                and known.size_bytes == size
            ):
                if known.collection != file_collection:
                    recollect[known.book_id] = file_collection
                skipped += 1
                continue
            try:
                loaded = self._load_book_detailed(book_path)
            except Exception as exc:  # noqa: BLE001 - одна битая книга не блокирует импорт
                errors.append((str(book_path), str(exc)))
                continue
            existed = self._library.get(loaded.book_id) or self._library.find_by_path(book_path)
            chapters_count = (
                len(loaded.chapters)
                if loaded.chapters
                else len(split_chapters(loaded.text, keyword, mode=toc_mode, pattern=toc_pattern))
            )
            record = build_record(
                book_id=loaded.book_id,
                path=str(book_path),
                title=loaded.title,
                author=loaded.author,
                format=loaded.format,
                chapters=chapters_count,
                words=basic_stats(loaded.text).words,
                size_bytes=loaded.size_bytes,
                collection=file_collection,
                text=loaded.text,
            )
            self._library.upsert(record, cover_data=loaded.cover, save=False)
            if existed is not None:
                updated += 1
            else:
                added += 1
        for name in set(recollect.values()):
            ids = [bid for bid, coll in recollect.items() if coll == name]
            self._library.set_collection_many(ids, name)
        if added or updated or skipped or recollect:
            self._library.save()
            if refresh_ui and self._library.last_save_error:
                self.statusBar().showMessage(
                    f"Библиотека не сохранена: {self._library.last_save_error}", 8000
                )
        if refresh_ui:
            self._refresh_recent_books()
        return ImportSummary(
            added=added,
            updated=updated,
            skipped=skipped,
            errors=tuple(errors),
            cancelled=cancelled,
        )

    def start_folder_import(
        self,
        folder: str | Path,
        *,
        collection: str | None = None,
        nested: bool = False,
        autostart: bool = True,
    ) -> tuple[QThread, _FolderImportWorker]:
        """Подготовить фоновый импорт папки; возвращает (поток, воркер) с сигналами.

        С ``autostart=False`` поток не запускается (вызывающий стартует
        сам, например после подключения обработчиков сигнала finished).
        """
        worker = _FolderImportWorker(self, Path(folder), collection, nested)
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)  # при падении поток обязан завершиться
        if autostart:
            thread.start()
        return thread, worker

    def _ask_import_collection(self, folder: str) -> tuple[str, bool] | None:
        """Диалог перед импортом: имя коллекции + вложенность по подпапкам."""
        from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox

        dialog = QDialog(self)
        dialog.setWindowTitle("Импорт папки")
        layout = QVBoxLayout(dialog)
        label = QLabel(f"Папка: {folder}")
        layout.addWidget(label)
        name_edit = QLineEdit(Path(folder).name)
        name_edit.setPlaceholderText("Название коллекции (пустое — без коллекции)")
        layout.addWidget(name_edit)
        nested_box = QCheckBox("Подпапки — вложенные коллекции по относительному пути")
        layout.addWidget(nested_box)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return name_edit.text().strip(), nested_box.isChecked()

    def open_import_folder_dialog(self) -> None:
        """Выбор папки и коллекции, затем фоновый импорт с прогрессом и отменой."""
        folder = QFileDialog.getExistingDirectory(self, "Папка с книгами")
        if not folder:
            return
        choice = self._ask_import_collection(folder)
        if choice is None:
            return
        collection, nested = choice
        thread, worker = self.start_folder_import(
            folder, collection=collection, nested=nested
        )
        self._import_thread = thread
        self._import_worker = worker
        progress = QProgressDialog(
            "Импорт книг…", "Отменить", 0, 0, self
        )
        progress.setWindowTitle("Импорт папки")
        progress.setModal(True)
        progress.setMinimumDuration(0)
        self._import_progress = progress
        progress.canceled.connect(worker.cancel)

        def _on_progress(done: int, total: int, path: str) -> None:
            if total > 0:
                progress.setMaximum(total)
            progress.setValue(done)
            progress.setLabelText(f"Импорт книг…\n{Path(path).name}")

        def _on_finished(summary) -> None:
            progress.setValue(progress.maximum())
            progress.close()
            thread.quit()
            thread.wait()
            self._refresh_recent_books()
            if self._library.last_save_error:
                self.statusBar().showMessage(
                    f"Библиотека не сохранена: {self._library.last_save_error}", 8000
                )
            lines = [
                f"Добавлено книг: {summary.added}",
                f"Обновлено уже бывших в библиотеке: {summary.updated}",
                f"Пропущено без изменений: {summary.skipped}",
            ]
            if summary.cancelled:
                lines.append("Импорт отменён пользователем.")
            if summary.errors:
                lines.append(f"Не удалось прочитать файлов: {len(summary.errors)}")
                for path, error in summary.errors[:5]:
                    lines.append(f"• {Path(path).name}: {error}")
            QMessageBox.information(self, "Импорт папки", "\n".join(lines))

        def _on_failed(message: str) -> None:
            progress.close()
            thread.quit()
            thread.wait()
            self._refresh_recent_books()
            QMessageBox.critical(
                self,
                "Импорт папки",
                f"Не удалось импортировать папку:\n{message}\n\n"
                "Подробности — в журнале bookanalyzer.log.",
            )

        worker.progress.connect(_on_progress)
        worker.finished.connect(_on_finished)
        worker.failed.connect(_on_failed)
        progress.show()

    # --- резервная копия библиотеки (ZIP) -----------------------------------

    # Ключи конфига, уходящие в резервную копию как метаданные (#28, meta_plus):
    # закладки, типографика, недавние книги, цель чтения, глобальные шрифты.
    _BACKUP_CONFIG_META_KEYS = (
        "bookmarks",
        "book_typography",
        "recent_books",
        "reading_goal_minutes",
        "font_family",
        "font_size",
        "line_spacing",
        "interface_font_size",
    )

    def export_backup(self, path: str | Path) -> BackupExportSummary:
        """Собрать библиотеку/заметки/обложки/журнал/мету конфига в ZIP (#28)."""
        books = self._library.list_books()
        covers: dict[str, bytes] = {}
        for record in books:
            for cover_path in (
                self._library.cover_path(record),
                self._library.custom_cover_path(record),
            ):
                if cover_path is None:
                    continue
                try:
                    covers[cover_path.name] = cover_path.read_bytes()
                except OSError as exc:
                    logger.warning(
                        "Обложка %s не прочитана для бэкапа: %s", cover_path, exc
                    )
        annotations = AnnotationStore(self._config.annotations_path).all()
        config_meta: dict[str, object] = {}
        for key in self._BACKUP_CONFIG_META_KEYS:
            value = self._config.get(key)
            if value is not None:
                config_meta[key] = value
        return write_backup_zip(
            path,
            books,
            annotations,
            covers,
            app_version=__version__,
            sessions=self._reading_store.list_sessions(),
            config_meta=config_meta,
        )

    def import_backup(self, path: str | Path) -> BackupImportSummary:
        """Прочитать ZIP-бэкап и слить его с текущей библиотекой."""
        return self.apply_backup_import(read_backup_zip(path))

    def apply_backup_import(self, data: BackupData) -> BackupImportSummary:
        """Слияние без дублей: книги — upsert, заметки/сессии — по id (#28).

        Обложки пишутся до upsert (запись из архива уже называет файл), но
        если сохранить библиотеку не удалось — импорт откатывается: новые
        обложки удаляются как сироты, библиотека перечитывается с диска,
        заметки/сессии/мета не применяются.
        """
        warnings = list(data.warnings)
        covers_dir = self._library.covers_dir
        pre_existing_covers: set[str] = set()
        if covers_dir.is_dir():
            pre_existing_covers = {
                entry.name for entry in covers_dir.iterdir() if entry.is_file()
            }
        written_covers: list[str] = []
        covers_written = 0
        for name, blob in data.covers.items():
            if self._library.write_cover_file(name, blob):
                covers_written += 1
                written_covers.append(Path(name).name)
        books_added = 0
        books_updated = 0
        for record in data.books:
            if self._library.get(record.book_id) is not None:
                books_updated += 1
            else:
                books_added += 1
            self._library.upsert(record, save=False)
            self._placeholder_pixmaps.pop(record.book_id, None)
        save_failed = False
        if data.books:
            self._library.save()
            save_failed = bool(self._library.last_save_error)
        if save_failed:
            logger.warning(
                "Библиотека после импорта бэкапа не сохранена (%s) — откат обложек",
                self._library.last_save_error,
            )
            for name in written_covers:
                if name not in pre_existing_covers:
                    with suppress(OSError):
                        (covers_dir / name).unlink(missing_ok=True)
            self._library.load()
            warnings.append(
                "Библиотека не сохранена — импорт отменён, "
                "только что записанные обложки удалены"
            )
            return BackupImportSummary(
                skipped_books=data.skipped_books,
                skipped_annotations=data.skipped_annotations,
                skipped_covers=data.skipped_covers,
                skipped_sessions=data.skipped_sessions,
                warnings=tuple(warnings),
            )
        annotations_added = 0
        if data.annotations:
            store = AnnotationStore(self._config.annotations_path)
            annotations_added = store.add_many(list(data.annotations))
        sessions_added = self._merge_reading_sessions(data.sessions)
        self._merge_config_meta(data.config_meta)
        self._refresh_recent_books()
        return BackupImportSummary(
            books_added=books_added,
            books_updated=books_updated,
            annotations_added=annotations_added,
            covers_written=covers_written,
            skipped_books=data.skipped_books,
            skipped_annotations=data.skipped_annotations,
            skipped_covers=data.skipped_covers,
            sessions_added=sessions_added,
            skipped_sessions=data.skipped_sessions,
            warnings=tuple(warnings),
        )

    def _merge_reading_sessions(self, sessions) -> int:
        """Слить журнал чтения из бэкапа по id сессий; вернуть число добавленных."""
        if not sessions:
            return 0
        existing_ids = {
            session.id
            for session in self._reading_store.list_sessions()
            if session.id
        }
        added = 0
        for session in sessions:
            if session.id and session.id in existing_ids:
                continue
            self._reading_store.append_session(session, save=False)
            if session.id:
                existing_ids.add(session.id)
            added += 1
        if added:
            self._reading_store.save()
        return added

    def _merge_config_meta(self, meta: dict) -> None:
        """Слить метаданные конфига из бэкапа, не затирая текущие значения (#28).

        Закладки и типографика книг дополняют отсутствующие записи;
        недавние книги объединяются; цель чтения и шрифты применяются,
        только если сейчас не заданы.
        """
        if not meta:
            return
        updates: dict[str, object] = {}
        for key in ("bookmarks", "book_typography"):
            incoming = meta.get(key)
            if isinstance(incoming, dict) and incoming:
                current = self._config.get(key)
                merged = dict(incoming)
                if isinstance(current, dict):
                    merged.update(current)  # текущее значение побеждает
                updates[key] = merged
        goal = meta.get("reading_goal_minutes")
        if (
            isinstance(goal, (int, float))
            and not isinstance(goal, bool)
            and self._config.get("reading_goal_minutes") is None
        ):
            updates["reading_goal_minutes"] = int(goal)
        for key in ("font_family", "font_size", "line_spacing"):
            if key in meta and self._config.get(key) is None:
                updates[key] = meta[key]
        recent = meta.get("recent_books")
        if isinstance(recent, list) and recent:
            current = self._config.get("recent_books")
            current_list = list(current) if isinstance(current, list) else []
            merged_recent = current_list + [
                path
                for path in recent
                if isinstance(path, str) and path not in current_list
            ]
            updates["recent_books"] = merged_recent
        if updates:
            self._config.set_many(updates)

    def open_export_backup_dialog(self) -> BackupExportSummary | None:
        """Выбор файла + экспорт с итоговым сообщением."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        suggested = str(Path.home() / f"bookanalyzer-backup-{stamp}.zip")
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить резервную копию", suggested, "ZIP-архив (*.zip)"
        )
        if not path:
            return None
        if not path.casefold().endswith(".zip"):
            path += ".zip"
        try:
            summary = self.export_backup(path)
        except BackupError as exc:
            QMessageBox.critical(self, "Резервная копия", str(exc))
            return None
        QMessageBox.information(
            self,
            "Резервная копия",
            f"Сохранено в {path}:\n"
            f"• книг: {summary.books}\n"
            f"• заметок: {summary.annotations}\n"
            f"• обложек: {summary.covers}\n"
            f"• сессий чтения: {summary.sessions}",
        )
        return summary

    def open_import_backup_dialog(self) -> BackupImportSummary | None:
        """Выбор архива, подтверждение по манифесту и слияние с библиотекой."""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Резервная копия BookAnalyzer",
            "",
            "ZIP-архив резервной копии (*.zip);;Все файлы (*)",
        )
        if not path:
            return None
        try:
            data = read_backup_zip(path)
        except BackupError as exc:
            QMessageBox.critical(self, "Импорт резервной копии", str(exc))
            return None
        when = data.exported_at or "неизвестна"
        # Явное предупреждение meta_plus (#28): в архиве нет файлов самих книг.
        question_lines = [
            f"В архиве (экспорт: {when}):",
            f"• книг: {len(data.books)}",
            f"• заметок: {len(data.annotations)}",
            f"• обложек: {len(data.covers)}",
            f"• сессий чтения: {len(data.sessions)}",
            "",
            (
                "Файлы самих книг в резервную копию не входят: после импорта "
                "их нужно положить на прежние места или перепривязать карточки "
                "(«Перепривязать…»), иначе книги будут «файл не найден»."
            ),
            (
                "Добавить в текущую библиотеку? Уже имеющиеся книги, заметки "
                "и сессии не будут продублированы; отсутствующие закладки, "
                "типографика и цель чтения дополнятся из архива."
            ),
        ]
        if data.warnings:
            question_lines.append("")
            question_lines.extend(f"Внимание: {w}" for w in data.warnings)
        answer = QMessageBox.question(
            self,
            "Импорт резервной копии",
            "\n".join(question_lines),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return None
        summary = self.apply_backup_import(data)
        lines = [
            f"Добавлено книг: {summary.books_added}",
            f"Обновлено уже бывших в библиотеке: {summary.books_updated}",
            f"Добавлено заметок: {summary.annotations_added}",
            f"Записано обложек: {summary.covers_written}",
            f"Добавлено сессий чтения: {summary.sessions_added}",
        ]
        skipped = (
            summary.skipped_books
            + summary.skipped_annotations
            + summary.skipped_covers
            + summary.skipped_sessions
        )
        if skipped:
            lines.append(
                f"Пропущено битых записей: {skipped} "
                f"(книг {summary.skipped_books}, заметок "
                f"{summary.skipped_annotations}, обложек {summary.skipped_covers}, "
                f"сессий {summary.skipped_sessions})"
            )
        lines.extend(f"Внимание: {warning}" for warning in summary.warnings)
        QMessageBox.information(self, "Импорт резервной копии", "\n".join(lines))
        return summary

    def _library_extra_haystacks(self) -> dict[str, str]:
        """Дополнительный текст для поиска по библиотеке: заметки и журнал чтения.

        Строится по ``book_id`` (и нормализованному пути — для легаси-записей
        без id) и перестраивается только при изменении файлов
        заметок/журнала: обновление карточек на каждый символ ввода
        в поиск при этом не перечитывает сторы с диска.
        """

        def _sig(path: Path) -> tuple[int, int] | None:
            try:
                stat = path.stat()
            except OSError:
                return None
            return (stat.st_mtime_ns, stat.st_size)

        sig = (
            _sig(self._config.annotations_path),
            _sig(self._config.reading_log_path),
        )
        if sig == self._search_index_sig:
            return self._search_extra_haystacks
        haystacks: dict[str, list[str]] = {}
        for annotation in AnnotationStore(self._config.annotations_path).all():
            text = f"{annotation.quote} {annotation.note}".strip().casefold()
            if not text:
                continue
            if annotation.book_id:
                haystacks.setdefault(annotation.book_id, []).append(text)
            if annotation.book_path:
                haystacks.setdefault(
                    "path:" + normalize_book_path(annotation.book_path), []
                ).append(text)
        for session in ReadingStore(self._config.reading_log_path).list_sessions():
            text = session.title.strip().casefold()
            if text and session.book_id:
                haystacks.setdefault(session.book_id, []).append(text)
        self._search_extra_haystacks = {
            key: " ".join(parts) for key, parts in haystacks.items()
        }
        self._search_index_sig = sig
        return self._search_extra_haystacks

    @staticmethod
    def _record_matches_query(
        record: BookRecord, query: str, extra_haystacks: dict[str, str]
    ) -> bool:
        """Найти ли карточку запросом: метаданные + заметки + журнал чтения."""
        if query in f"{record.display_title} {record.title} {record.display_author} {record.author} {record.path}".casefold():
            return True
        extra = extra_haystacks.get(record.book_id, "")
        if record.path:
            extra += extra_haystacks.get(
                "path:" + normalize_book_path(record.path), ""
            )
        return query in extra


    _PATH_EXISTS_TTL_SECONDS = 10.0

    def _record_file_exists(self, path: str) -> bool:
        """``Path.is_file()`` с TTL-кэшем (perf #7): проверки файла на диске
        не чаще раза в 10 с на путь; протухание кэша ограничено временем."""
        now = time.monotonic()
        cached = self._path_exists_cache.get(path)
        if cached is not None and now - cached[0] < self._PATH_EXISTS_TTL_SECONDS:
            return cached[1]
        exists = Path(path).is_file()
        self._path_exists_cache[path] = (now, exists)
        return exists

    def _refresh_recent_books(self) -> None:
        """Пересобрать карточки библиотеки (имя сохранено для совместимости)."""
        if not hasattr(self, "recent_books_list"):
            return
        self._seed_library_from_recent()
        selected_path = None
        current = self.recent_books_list.currentItem()
        if current is not None:
            selected_path = current.data(Qt.ItemDataRole.UserRole)
        self.recent_books_list.clear()

        order = "recent"
        combo = getattr(self, "library_sort_combo", None)
        if combo is not None:
            order = str(combo.currentData() or "recent")
        query = ""
        search = getattr(self, "library_search_edit", None)
        if search is not None:
            query = search.text().strip().casefold()
        collection_filter = self._sync_collection_combo()
        records = self._library.list_books(order)
        extra_haystacks = self._library_extra_haystacks() if query else {}
        shown = 0
        for record in records:
            if collection_filter is not None and record.collection != collection_filter:
                continue
            if query and not self._record_matches_query(
                record, query, extra_haystacks
            ):
                continue
            item = QListWidgetItem(self._library_item_text(record))
            item.setIcon(self._cover_icon(record))
            item.setData(Qt.ItemDataRole.UserRole, record.path)
            item.setData(Qt.ItemDataRole.UserRole + 1, record.book_id)
            item.setToolTip(
                "\n".join(
                    p
                    for p in (
                        record.display_title,
                        record.display_author,
                        f"Коллекция: {record.collection}" if record.collection else "",
                        record.path,
                    )
                    if p
                )
            )
            if not self._record_file_exists(record.path):
                item.setForeground(QColor("#8a8a8a"))
            self.recent_books_list.addItem(item)
            if selected_path == record.path:
                self.recent_books_list.setCurrentItem(item)
            shown += 1
        empty_label = getattr(self, "library_empty_label", None)
        if empty_label is not None:
            if not records:
                empty_label.setText("Библиотека пуста — загрузите книгу")
                empty_label.setVisible(True)
            elif shown == 0:
                empty_label.setText("Ничего не найдено по запросу")
                empty_label.setVisible(True)
            else:
                empty_label.setVisible(False)

    def _on_library_context_menu(self, position) -> None:
        item = self.recent_books_list.itemAt(position)
        if item is None:
            return
        path = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if not path:
            return
        menu = QMenu(self)
        open_action = menu.addAction("Открыть")
        resume_action = None
        if self._config.get_bookmark(path):
            resume_action = menu.addAction("Продолжить с закладки")
        folder_action = None
        if Path(path).parent.is_dir():
            folder_action = menu.addAction("Открыть папку с книгой")
        collection_action = menu.addAction("В коллекцию…")
        clear_collection_action = None
        relink_action = None
        record = self._library.find_by_path(path)
        if record is not None and not Path(path).is_file():
            relink_action = menu.addAction("Перепривязать…")
        if record is not None and record.collection:
            clear_collection_action = menu.addAction("Убрать из коллекции")
        properties_action = None
        if record is not None:
            properties_action = menu.addAction("Свойства…")
        menu.addSeparator()
        remove_action = menu.addAction("Убрать из библиотеки")
        chosen = menu.exec(self.recent_books_list.viewport().mapToGlobal(position))
        if chosen is open_action:
            self.open_recent_book(path)
        elif resume_action is not None and chosen is resume_action:
            if self.load_book(path):
                self.open_bookmark()
        elif folder_action is not None and chosen is folder_action:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))
        elif chosen is collection_action:
            current_name = record.collection if record is not None else ""
            name, accepted = QInputDialog.getText(
                self,
                "Коллекция",
                "Название коллекции (пустое — без коллекции):",
                text=current_name,
            )
            if accepted:
                self.assign_collection(path, name)
        elif clear_collection_action is not None and chosen is clear_collection_action:
            self.assign_collection(path, "")
        elif relink_action is not None and chosen is relink_action:
            assert record is not None
            self._on_relink_book(record)
        elif properties_action is not None and chosen is properties_action:
            assert record is not None
            self._edit_book_properties(record)
        elif chosen is remove_action:
            self.remove_from_library(path)

    def _edit_book_properties(self, record: BookRecord) -> None:
        """Диалог свойств книги: свои название/автор/обложка (#56)."""
        dialog = BookPropertiesDialog(
            record,
            self._cover_pixmap(record),
            self._pixmap_for_cover_name(
                record.cover, self._library.cover_path(record)
            ),
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        book_id = record.book_id
        self._library.set_custom_title(book_id, dialog.custom_title())
        self._library.set_custom_author(book_id, dialog.custom_author())
        action, pending = dialog.cover_action()
        cover_failed = False
        if action == "set" and pending is not None:
            cover_failed = (
                self._library.set_custom_cover(book_id, pending[0], pending[1])
                is None
            )
        elif action == "clear":
            self._library.clear_custom_cover(book_id)
        for name in (record.cover, record.custom_cover):
            self._cover_pixmaps.pop(name, None)
        updated = self._library.get(book_id)
        if updated is not None:
            self._cover_pixmaps.pop(updated.effective_cover, None)
        self._placeholder_pixmaps.pop(record.book_id, None)
        self._refresh_recent_books()
        shown_title = (updated or record).display_title
        if self._library.last_save_error:
            self.statusBar().showMessage(
                f"Библиотека не сохранена: {self._library.last_save_error}", 8000
            )
        elif cover_failed:
            self.statusBar().showMessage(
                "Обложка не сохранена: неподходящий формат или слишком большой файл",
                8000,
            )
        else:
            self.statusBar().showMessage(
                f"Свойства книги «{shown_title}» сохранены", 5000
            )

    def closeEvent(self, event) -> None:
        """Не выходить молча с несохранённым конфигом (ошибка записи)."""
        error = getattr(self._config, "last_save_error", None)
        if error:
            answer = QMessageBox.question(
                self,
                "Настройки не сохранены",
                f"Не удалось сохранить конфиг:\n{error}\n\n"
                "Выйти без сохранения этих изменений?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        super().closeEvent(event)

    def library_books(self, order: str = "recent") -> list[BookRecord]:
        """Записи библиотеки в порядке сортировки (свежие — первыми)."""
        return self._library.list_books(order)

    def recent_book_paths(self) -> list[str]:
        paths: list[str] = []
        for row in range(self.recent_books_list.count()):
            item = self.recent_books_list.item(row)
            if item is not None:
                paths.append(str(item.data(Qt.ItemDataRole.UserRole)))
        return paths

    def _on_recent_double_clicked(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(path, str):
            self.open_recent_book(path)

    def open_recent_book(self, path: str | Path) -> ReaderWindow | None:
        """Открыть недавнюю книгу: с закладки, если есть, иначе с начала."""
        if not self.load_book(path):
            # Файл мог переехать: сначала молча ищем по book_id в
            # известных папках и перепривязываем карточку.
            record = self._library.find_by_path(path)
            if record is not None and self._find_and_relink_missing(record):
                updated = self._library.get(record.book_id) or record
                if not self.load_book(updated.path):
                    return None
            else:
                return None
        return self.open_bookmark() or self.open_reader()

    def _schedule_restore_last_book(self) -> None:
        last = self._config.get("last_book")
        if isinstance(last, str) and last and Path(last).is_file():
            # После показа главного окна: загрузить книгу и, если есть
            # закладка, сразу перейти к читалке на сохранённой позиции.
            QTimer.singleShot(0, self._restore_last_book)

    def _restore_last_book(self) -> None:
        last = self._config.get("last_book")
        if not isinstance(last, str) or not Path(last).is_file():
            return
        try:
            loaded = read_book_full_detailed(last)
        except Exception:  # noqa: BLE001 - автозагрузка не должна ронять старт
            return
        self.load_text(
            loaded.text, last, record_recent=False, chapters=loaded.chapters, loaded=loaded
        )
        if self._config.get_bookmark(last):
            self.open_bookmark()

    @property
    def text(self) -> str:
        return self._text

    @property
    def filepath(self) -> str | None:
        return self._filepath

    # --- Окна --------------------------------------------------------------------

    def open_settings(self) -> None:
        dialog = SettingsDialog(self._config, self)
        if dialog.exec() == SettingsDialog.DialogCode.Accepted:
            self._on_settings_saved()

    def _on_settings_saved(self) -> None:
        """Применить настройки: QSS без пересоздания виджетов (legacy сбрасывал
        статистику), читалку пересобрать (разделитель глав мог измениться —
        позиция при этом сохраняется в закладку), аналитику закрыть."""
        self.apply_theme()
        self._dispose_reader()
        self._dispose_analytics()
        self._dispose_folder_search()
        self.statusBar().showMessage("Настройки сохранены")

    def _dispose_reader(self) -> None:
        reader = self._reader_window
        if reader is None:
            return
        reader.save_bookmark()
        self._stack.removeWidget(reader)
        reader.hide()
        reader.deleteLater()
        self._reader_window = None
        self._stack.setCurrentWidget(self.home_page)

    def _dispose_analytics(self) -> None:
        analytics = self._analytics_window
        if analytics is None:
            return
        self._analytics_window = None
        # Текущее окно из кэша убираем; кэшированные окна других книг
        # оставляем — ключ включает отпечаток книги, keyword и версию
        # алгоритма, устаревшие совпадения невозможны, объём режет LRU.
        for key in [k for k, w in self._analytics_cache.items() if w is analytics]:
            del self._analytics_cache[key]
        self._stack.removeWidget(analytics)
        analytics.hide()
        analytics.shutdown_background_work()
        analytics.deleteLater()
        self._stack.setCurrentWidget(self.home_page)

    def _cache_analytics(self, key: tuple, analytics: AnalyticsWindow) -> None:
        """Положить окно аналитики в кэш (LRU, не больше MAX_CACHED_ANALYTICS)."""
        cache = self._analytics_cache
        cache[key] = analytics
        cache.move_to_end(key)
        while len(cache) > MAX_CACHED_ANALYTICS:
            _old_key, evicted = cache.popitem(last=False)
            if evicted is analytics:
                continue
            self._stack.removeWidget(evicted)
            evicted.hide()
            if isinstance(evicted, AnalyticsWindow):
                evicted.shutdown_background_work()
            evicted.deleteLater()

    def _retire_analytics(self) -> None:
        """Закрыть аналитику, но сохранить виджет в кэше для той же книги."""
        analytics = self._analytics_window
        if analytics is None:
            return
        self._stack.removeWidget(analytics)
        analytics.hide()
        self._analytics_window = None
        self._cache_analytics(self._analytics_book_key(), analytics)

    def open_folder_search(self) -> FolderSearchWindow:
        """Показать страницу папкового поиска (создаётся один раз, переиспользуется)."""
        window = self._folder_search_window
        if window is None:
            window = FolderSearchWindow(self, config=self._config)
            window.back_requested.connect(self._show_home)
            window.hit_activated.connect(self._open_search_hit)
            self._folder_search_window = window
        self._stack.addWidget(window)
        self._stack.setCurrentWidget(window)
        return window

    def _retire_folder_search(self) -> None:
        """Снять страницу поиска со стека, сохранив виджет для повторного открытия."""
        window = self._folder_search_window
        if window is None:
            return
        if self._stack.indexOf(window) >= 0:
            self._stack.removeWidget(window)
        window.hide()

    def _dispose_folder_search(self) -> None:
        window = self._folder_search_window
        self._folder_search_window = None
        if window is None:
            return
        if self._stack.indexOf(window) >= 0:
            self._stack.removeWidget(window)
        window.hide()
        window.deleteLater()

    def _open_search_hit(
        self, path: str, query: str, offset: int, case_sensitive: bool, whole_word: bool
    ) -> None:
        """Открыть файл из результатов папкового поиска точно на совпадении."""
        fmt = classify_text_name(Path(path).name)
        if fmt in ("txt", "epub", "fb2"):
            opened = self.load_book(path)
        else:
            opened = self.load_extracted_document(path)
        if not opened:
            return
        reader = self.open_reader()
        if reader is None:
            return
        reader.search_edit.setText(query)
        hits = reader.run_global_search(
            query, whole_word=whole_word, case_sensitive=case_sensitive
        )
        target = next((hit for hit in hits if hit.offset == offset), None)
        if target is None and hits:
            target = hits[0]
        if target is not None:
            reader.jump_to_search_hit(target)

    def open_reading_stats(self) -> ReadingStatsWindow:
        """Показать страницу статистики чтения (данные журнала — на момент открытия)."""
        window = self._reading_stats_window
        if window is None:
            window = ReadingStatsWindow(self)
            window.back_requested.connect(self._show_home)
            window.goal_changed.connect(self._save_reading_goal)
            self._reading_stats_window = window
        self._stack.addWidget(window)
        raw_goal = self._config.get("reading_goal_minutes")
        goal = 20 if raw_goal is None else int(raw_goal)
        window.refresh(
            self._reading_store.list_sessions(),
            {record.book_id: record.display_title for record in self._library.list_books()},
            goal_minutes=goal,
        )
        self._stack.setCurrentWidget(window)
        return window

    def _save_reading_goal(self, minutes: int) -> None:
        self._config.set("reading_goal_minutes", int(minutes))

    def _retire_reading_stats(self) -> None:
        """Снять страницу статистики со стека, сохранив виджет."""
        window = self._reading_stats_window
        if window is None:
            return
        if self._stack.indexOf(window) >= 0:
            self._stack.removeWidget(window)
        window.hide()

    def _analytics_book_key(self) -> tuple:
        """Ключ кэша аналитики: книга целиком + keyword + версия алгоритма.

        Отпечаток книги сам по себе keyword не ловит (разбиение могло
        совпасть при другом keyword), а смена алгоритма в core должна
        инвалидировать уже посчитанные окна.
        """
        fingerprint = tuple(
            (c.chapter_id, c.title, len(c.content))
            for c in (self._book_chapters or ())
        )
        return (
            self._filepath,
            len(self._text),
            fingerprint,
            tuple(self._config.get_keywords()),
            str(self._config.get("toc_mode") or "auto"),
            str(self._config.get("toc_regex") or ""),
            ANALYSIS_ALGORITHM_VERSION,
        )

    def _show_home(self) -> None:
        # Возврат домой: закладка читалки уже сохранена (hideEvent) —
        # обновим прогресс недавних и видимость кнопки продолжения.
        self._retire_folder_search()
        self._retire_reading_stats()
        self._refresh_recent_books()
        self._refresh_bookmark_button()
        self._stack.setCurrentWidget(self.home_page)

    @property
    def on_home_page(self) -> bool:
        return self._stack.currentWidget() is self.home_page

    def _show_reader(self, reader: ReaderWindow) -> ReaderWindow:
        self._retire_analytics()
        self._retire_folder_search()
        self._retire_reading_stats()
        self._dispose_reader()
        reader.back_requested.connect(self._show_home)
        reader.text_saved.connect(self._on_reader_text_saved)
        self._reader_window = reader
        self._stack.addWidget(reader)
        self._stack.setCurrentWidget(reader)
        return reader

    def _on_reader_text_saved(self, path: str) -> None:
        """Читалка сохранила правки книги: перечитать с диска и открыть заново.

        Перезапись идёт тем же загрузчиком, что открывает файлы этого формата
        (txt/epub/fb2 — load_book, остальное — извлечение): копия попадает
        в библиотеку отдельной карточкой, оригинал при перезаписи обновляется.
        """
        fmt = classify_text_name(Path(path).name)
        if fmt in ("txt", "epub", "fb2"):
            opened = self.load_book(path)
        else:
            opened = self.load_extracted_document(path)
        if opened:
            self.open_reader()
            self.statusBar().showMessage(f"Сохранено: {Path(path).name}", 5000)

    def _open_reader_with_query(self, query: str, exact_form: bool = True) -> None:
        """Открыть читалку и найти слово из «Лаборатории текста» по всей книге.

        ``exact_form`` — настройка «Точная форма слова» из аналитики (#22):
        True — только целое слово, False — подстрока (все словоформы).
        """
        reader = self.open_reader()
        if reader is not None:
            reader.apply_search_query(query.strip(), whole_word=exact_form)

    def open_reader(self) -> ReaderWindow | None:
        if not self._text:
            return None
        return self._show_reader(
            ReaderWindow(
                self,
                self._text,
                self._config,
                self._filepath,
                chapters=self._book_chapters,
                chapter_spans=self._book_chapter_spans,
                reading_store=self._reading_store,
                book_title=self._book_title,
                book_author=self._book_author,
                book_format=self._book_format,
            )
        )

    def open_bookmark(self) -> ReaderWindow | None:
        if not self._filepath or not self._text:
            return None
        bookmark = self._config.get_bookmark(self._filepath)
        if not bookmark:
            return None
        chapter = int(bookmark.get("chapter", 0))
        chapter_id = str(bookmark.get("chapter_id") or "")
        if chapter_id and self._book_chapters:
            ids = [c.chapter_id for c in self._book_chapters]
            if chapter_id in ids:
                chapter = ids.index(chapter_id)  # spine мог переупорядочиться
        return self._show_reader(
            ReaderWindow(
                self,
                self._text,
                self._config,
                self._filepath,
                chapter,
                float(bookmark.get("yview", 0.0)),
                chapters=self._book_chapters,
                chapter_spans=self._book_chapter_spans,
                reading_store=self._reading_store,
                book_title=self._book_title,
                book_author=self._book_author,
                book_format=self._book_format,
            )
        )

    def open_analytics(self) -> AnalyticsWindow | None:
        if not self._text:
            return None
        if self._analytics_window is not None:
            self._stack.setCurrentWidget(self._analytics_window)
            return self._analytics_window
        self._dispose_reader()
        key = self._analytics_book_key()
        cached = self._analytics_cache.get(key)
        if cached is not None:
            analytics = cached  # вкладки уже посчитаны — не пересчитываем
            self._analytics_cache.move_to_end(key)
            self._analytics_window = analytics
            if self._stack.indexOf(analytics) < 0:
                self._stack.addWidget(analytics)
            self._stack.setCurrentWidget(analytics)
            return analytics
        analytics = AnalyticsWindow(
            self, self._text, self._config, chapters=self._book_chapters
        )
        analytics.back_requested.connect(self._show_home)
        analytics.word_activated.connect(self._open_reader_with_query)
        self._analytics_window = analytics
        self._cache_analytics(key, analytics)
        self._stack.addWidget(analytics)
        self._stack.setCurrentWidget(analytics)
        return analytics
