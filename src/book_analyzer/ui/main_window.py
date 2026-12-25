# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Главное окно: загрузка книги, базовая статистика, переходы в окна."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from book_analyzer import __version__
from book_analyzer.config import ConfigManager
from book_analyzer.core import (
    Chapter,
    basic_stats,
    format_int,
    format_reading_time,
    read_book_full,
    split_chapters,
)
from book_analyzer.ui.analytics_window import AnalyticsWindow
from book_analyzer.ui.fonts import ensure_fonts_registered
from book_analyzer.ui.reader_window import ReaderWindow
from book_analyzer.ui.settings_dialog import SettingsDialog
from book_analyzer.ui.theme import get_stylesheet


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
        self._reader_window: ReaderWindow | None = None
        self._analytics_window: AnalyticsWindow | None = None
        # Кэш закрытой аналитики для той же книги: вкладки уже посчитаны,
        # пересчитывать с нуля при каждом открытии не нужно.
        self._analytics_cache: tuple[tuple, AnalyticsWindow] | None = None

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

        recent_group = QGroupBox("Недавние книги (двойной клик — открыть)")
        recent_layout = QVBoxLayout(recent_group)
        self.recent_books_list = QListWidget()
        self.recent_books_list.setObjectName("recentBooksList")
        self.recent_books_list.setMinimumHeight(110)
        self.recent_books_list.setMaximumHeight(170)
        self.recent_books_list.itemDoubleClicked.connect(
            self._on_recent_double_clicked
        )
        recent_layout.addWidget(self.recent_books_list)
        layout.addWidget(recent_group)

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
            self, "Открыть книгу", "", "Книги (*.txt *.epub)"
        )
        if path:
            self.load_book(path)

    def load_book(self, path: str | Path) -> bool:
        """Загрузить книгу с диска (.txt/.epub); False при ошибке чтения."""
        try:
            text, chapters = read_book_full(path)
        except Exception as exc:  # noqa: BLE001 -legacy показывал текст ошибки
            QMessageBox.critical(self, "Ошибка", str(exc))
            return False
        self.load_text(text, str(path), chapters=chapters)
        return True

    def load_text(
        self,
        text: str,
        filepath: str | None = None,
        record_recent: bool = True,
        chapters: list[Chapter] | None = None,
    ) -> None:
        """Установить текст книги (для тестовой загрузки без диалога файла)."""
        self._text = text
        self._filepath = filepath
        self._book_chapters = list(chapters) if chapters else None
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
            if record_recent:
                keyword = str(self._config.get("keyword") or "глава")
                self._record_recent_book(
                    filepath,
                    chapters=len(self._book_chapters)
                    if self._book_chapters
                    else len(split_chapters(text, keyword)),
                    words=stats.words,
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

    def _refresh_recent_books(self) -> None:
        if not hasattr(self, "recent_books_list"):
            return
        self.recent_books_list.clear()
        recent = self._config.get("recent_books")
        if not isinstance(recent, list):
            return
        meta = self._config.get("book_meta")
        meta = meta if isinstance(meta, dict) else {}
        for path in recent:
            if not isinstance(path, str):
                continue
            label = Path(path).name or path
            bookmark = self._config.get_bookmark(path)
            entry = meta.get(path)
            if bookmark and isinstance(entry, dict) and entry.get("chapters"):
                try:
                    chapter = int(bookmark.get("chapter", 0)) + 1
                    label += f" — глава {chapter} из {entry['chapters']}"
                except (TypeError, ValueError):
                    pass
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            self.recent_books_list.addItem(item)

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
            text, chapters = read_book_full(last)
        except Exception:  # noqa: BLE001 - автозагрузка не должна ронять старт
            return
        self.load_text(text, last, record_recent=False, chapters=chapters)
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
        self._analytics_window = None
        if self._analytics_cache is not None and (
            analytics is None or self._analytics_cache[1] is analytics
        ):
            cached = self._analytics_cache[1]
            self._analytics_cache = None
            if cached is not analytics:
                self._stack.removeWidget(cached)
                cached.hide()
                cached.deleteLater()
        if analytics is None:
            return
        self._stack.removeWidget(analytics)
        analytics.hide()
        analytics.deleteLater()
        self._stack.setCurrentWidget(self.home_page)

    def _retire_analytics(self) -> None:
        """Закрыть аналитику, но сохранить виджет в кэше для той же книги."""
        analytics = self._analytics_window
        if analytics is None:
            return
        self._stack.removeWidget(analytics)
        analytics.hide()
        self._analytics_window = None
        self._analytics_cache = (self._analytics_book_key(), analytics)

    def _analytics_book_key(self) -> tuple:
        fingerprint = tuple(
            (c.chapter_id, c.title, len(c.content))
            for c in (self._book_chapters or ())
        )
        return (self._filepath, len(self._text), fingerprint)

    def _show_home(self) -> None:
        # Возврат домой: закладка читалки уже сохранена (hideEvent) —
        # обновим прогресс недавних и видимость кнопки продолжения.
        self._refresh_recent_books()
        self._refresh_bookmark_button()
        self._stack.setCurrentWidget(self.home_page)

    @property
    def on_home_page(self) -> bool:
        return self._stack.currentWidget() is self.home_page

    def _show_reader(self, reader: ReaderWindow) -> ReaderWindow:
        self._retire_analytics()
        self._dispose_reader()
        reader.back_requested.connect(self._show_home)
        self._reader_window = reader
        self._stack.addWidget(reader)
        self._stack.setCurrentWidget(reader)
        return reader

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
        cached = self._analytics_cache
        if cached is not None and cached[0] == key:
            analytics = cached[1]  # вкладки уже посчитаны — не пересчитываем
            self._analytics_window = analytics
            self._stack.addWidget(analytics)
            self._stack.setCurrentWidget(analytics)
            return analytics
        if cached is not None:
            self._analytics_cache = None
            self._stack.removeWidget(cached[1])
            cached[1].hide()
            cached[1].deleteLater()
        analytics = AnalyticsWindow(
            self, self._text, self._config, chapters=self._book_chapters
        )
        analytics.back_requested.connect(self._show_home)
        self._analytics_window = analytics
        self._analytics_cache = (key, analytics)
        self._stack.addWidget(analytics)
        self._stack.setCurrentWidget(analytics)
        return analytics
