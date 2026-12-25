# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Читалка: оглавление, текст главы, поиск, закладки."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.config import ConfigManager
from book_analyzer.core import Chapter, chapters_containing, split_chapters


class ReaderWindow(QDialog):
    """Окно чтения одной книги (главы — из ``core.split_chapters``)."""

    def __init__(
        self,
        parent: QWidget | None,
        text: str,
        config: ConfigManager,
        filepath: str | None = None,
        start_chapter: int = 0,
        start_yview: float = 0.0,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._filepath = filepath
        self._full_text = text
        self._keyword = str(config.get("keyword") or "глава")
        self._chapters: list[Chapter] = split_chapters(
            text,
            self._keyword,
            intro_title="Вступление / Без названия",
            empty_title="Весь текст / Без глав",
        )
        self._current_index = 0
        self._loading = False
        self._highlight_selections: list[QTextEdit.ExtraSelection] = []

        self.setObjectName("readerWindow")
        self.setWindowTitle("Чтение")
        self.resize(1100, 750)
        self._build_ui()

        for chapter in self._chapters:
            self.chapter_list.addItem(chapter.title)
        self.load_chapter(start_chapter, start_yview)

    # --- UI -----------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("readerSplitter")
        root.addWidget(splitter)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        title = QLabel("Оглавление")
        title.setObjectName("tocTitle")
        left_layout.addWidget(title)
        self.chapter_list = QListWidget()
        self.chapter_list.setObjectName("chapterList")
        self.chapter_list.setMinimumWidth(220)
        self.chapter_list.currentRowChanged.connect(self._on_toc_changed)
        left_layout.addWidget(self.chapter_list)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)

        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("Поиск:"))
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("searchEdit")
        self.search_edit.returnPressed.connect(self.search_in_chapter)
        toolbar.addWidget(self.search_edit)
        self.search_in_chapter_button = QPushButton("В главе")
        self.search_in_chapter_button.setObjectName("searchInChapterButton")
        self.search_in_chapter_button.clicked.connect(self.search_in_chapter)
        toolbar.addWidget(self.search_in_chapter_button)
        self.search_global_button = QPushButton("Везде")
        self.search_global_button.setObjectName("searchGlobalButton")
        self.search_global_button.clicked.connect(self._search_global_clicked)
        toolbar.addWidget(self.search_global_button)
        toolbar.addStretch()
        self.bookmark_button = QPushButton("Сделать закладку")
        self.bookmark_button.setObjectName("bookmarkButton")
        self.bookmark_button.setVisible(self._filepath is not None)
        self.bookmark_button.clicked.connect(self._bookmark_clicked)
        toolbar.addWidget(self.bookmark_button)
        right_layout.addLayout(toolbar)

        self.text_area = QTextEdit()
        self.text_area.setObjectName("readerText")
        self.text_area.setReadOnly(True)
        self._apply_reader_font()
        right_layout.addWidget(self.text_area)

        nav = QHBoxLayout()
        self.prev_button = QPushButton("< Пред. глава")
        self.prev_button.setObjectName("prevChapterButton")
        self.prev_button.clicked.connect(self.prev_chapter)
        nav.addWidget(self.prev_button)
        self.chapter_info_label = QLabel("")
        self.chapter_info_label.setObjectName("chapterInfoLabel")
        self.chapter_info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav.addWidget(self.chapter_info_label)
        self.next_button = QPushButton("След. глава >")
        self.next_button.setObjectName("nextChapterButton")
        self.next_button.clicked.connect(self.next_chapter)
        nav.addWidget(self.next_button)
        right_layout.addLayout(nav)

        splitter.addWidget(right)
        splitter.setSizes([250, 850])

    def _apply_reader_font(self) -> None:
        font = QFont(
            str(self._config.get("font_family") or "Georgia"),
            int(self._config.get("font_size") or 14),
        )
        self.text_area.setFont(font)

    # --- Состояние ------------------------------------------------------------

    @property
    def chapters(self) -> list[Chapter]:
        return list(self._chapters)

    @property
    def current_chapter_index(self) -> int:
        return self._current_index

    def load_chapter(self, index: int, yview_pos: float = 0.0) -> None:
        """Показать главу; индекс вне диапазона откатывается к первой."""
        if index < 0 or index >= len(self._chapters):
            index = 0
        self._current_index = index
        chapter = self._chapters[index]

        self._loading = True
        if self.chapter_list.currentRow() != index:
            self.chapter_list.setCurrentRow(index)
        self._loading = False

        self._apply_reader_font()
        self.text_area.setPlainText(f"{chapter.title}\n\n{chapter.content}")
        self._highlight_selections = []
        self.text_area.setExtraSelections([])

        bar = self.text_area.verticalScrollBar()
        bar.setValue(round(max(0.0, min(1.0, yview_pos)) * max(1, bar.maximum())))

        self.chapter_info_label.setText(
            f"Глава {index + 1} из {len(self._chapters)}"
        )
        self.prev_button.setEnabled(index > 0)
        self.next_button.setEnabled(index < len(self._chapters) - 1)

    def next_chapter(self) -> None:
        if self._current_index < len(self._chapters) - 1:
            self.load_chapter(self._current_index + 1)

    def prev_chapter(self) -> None:
        if self._current_index > 0:
            self.load_chapter(self._current_index - 1)

    def _on_toc_changed(self, row: int) -> None:
        if self._loading or row < 0:
            return
        self.load_chapter(row)

    # --- Поиск и закладки ------------------------------------------------------

    def search_in_chapter(self) -> int:
        """Подсветить все вхождения запроса в текущей главе; вернуть число."""
        query = self.search_edit.text().strip()
        self._highlight_selections = []
        if not query:
            self.text_area.setExtraSelections([])
            return 0

        document = self.text_area.document()
        cursor = QTextCursor(document)
        first_cursor: QTextCursor | None = None
        while True:
            found = document.find(query, cursor)
            if found.isNull():
                break
            selection = QTextEdit.ExtraSelection()
            fmt = QTextCharFormat()
            fmt.setBackground(QColor("yellow"))
            fmt.setForeground(QColor("black"))
            selection.format = fmt
            selection.cursor = found
            self._highlight_selections.append(selection)
            if first_cursor is None:
                first_cursor = QTextCursor(found)
            cursor.setPosition(found.position())
        self.text_area.setExtraSelections(self._highlight_selections)
        if first_cursor is not None:
            # Свернуть курсор в начало первого совпадения: иначе системное
            # выделение перекрывает жёлтую подсветку ExtraSelection.
            view_cursor = QTextCursor(first_cursor)
            view_cursor.setPosition(first_cursor.position())
            self.text_area.setTextCursor(view_cursor)
            self.text_area.ensureCursorVisible()
        return len(self._highlight_selections)

    def find_chapters(self, query: str) -> list[str]:
        """Главы, содержащие запрос в теле (без всплывающих окон — для тестов)."""
        return chapters_containing(self._chapters, query.strip())

    def _search_global_clicked(self) -> None:
        query = self.search_edit.text().strip()
        if not query:
            return
        matches = self.find_chapters(query)
        msg = "\n".join(f"• {title}" for title in matches) or "Ничего не найдено"
        QMessageBox.information(self, "Результаты поиска", msg)

    def scroll_ratio(self) -> float:
        bar = self.text_area.verticalScrollBar()
        maximum = bar.maximum()
        if maximum <= 0:
            return 0.0
        return bar.value() / maximum

    def save_bookmark(self) -> bool:
        """Сохранить текущую главу и позицию прокрутки (доля 0..1) в конфиг."""
        if not self._filepath:
            return False
        self._config.save_bookmark(
            self._filepath, self._current_index, self.scroll_ratio()
        )
        return True

    def _bookmark_clicked(self) -> None:
        if self.save_bookmark():
            QMessageBox.information(self, "Закладка", "Сохранено")
