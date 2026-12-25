# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Читалка: оглавление, текст главы, поиск, закладки."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.config import ConfigManager
from book_analyzer.core import Chapter, chapters_containing, split_chapters
from book_analyzer.ui.fonts import ensure_fonts_registered, font_families
from book_analyzer.ui.theme import THEMES, get_stylesheet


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
        ensure_fonts_registered(config)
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
        self._typography_syncing = False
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
        self.typography_button = QPushButton("Aa")
        self.typography_button.setObjectName("typographyButton")
        self.typography_button.setToolTip("Оформление текста")
        self.typography_button.setCheckable(True)
        toolbar.addWidget(self.typography_button)
        right_layout.addLayout(toolbar)

        self.typography_panel = self._build_typography_panel()
        self.typography_panel.setVisible(False)
        self.typography_button.toggled.connect(self.typography_panel.setVisible)
        right_layout.addWidget(self.typography_panel)

        self.text_area = QTextEdit()
        self.text_area.setObjectName("readerText")
        self.text_area.setReadOnly(True)
        self._apply_typography()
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

    def _build_typography_panel(self) -> QWidget:
        """Панель «Aa»: шрифт, размер, интервал строк, тема — всё вживую."""
        panel = QWidget()
        panel.setObjectName("typographyPanel")
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)

        layout.addWidget(QLabel("Шрифт:"))
        self.typography_font_combo = QComboBox()
        self.typography_font_combo.setObjectName("readerFontCombo")
        self.typography_font_combo.setMinimumWidth(180)
        self.typography_font_combo.addItems(font_families() or ["Literata"])
        current_font = str(self._config.get("font_family") or "Literata")
        font_index = self.typography_font_combo.findText(current_font)
        if font_index < 0:
            self.typography_font_combo.insertItem(0, current_font)
            font_index = 0
        self.typography_font_combo.setCurrentIndex(font_index)
        layout.addWidget(self.typography_font_combo)

        layout.addWidget(QLabel("Размер:"))
        self.typography_size_slider = QSlider(Qt.Orientation.Horizontal)
        self.typography_size_slider.setObjectName("readerFontSizeSlider")
        self.typography_size_slider.setRange(8, 40)
        self.typography_size_spin = QSpinBox()
        self.typography_size_spin.setObjectName("readerFontSizeSpin")
        self.typography_size_spin.setRange(8, 40)
        layout.addWidget(self.typography_size_slider)
        layout.addWidget(self.typography_size_spin)

        layout.addWidget(QLabel("Интервал:"))
        self.typography_line_spacing_slider = QSlider(Qt.Orientation.Horizontal)
        self.typography_line_spacing_slider.setObjectName("readerLineSpacingSlider")
        self.typography_line_spacing_slider.setRange(90, 180)
        self.typography_line_spacing_spin = QSpinBox()
        self.typography_line_spacing_spin.setObjectName("readerLineSpacingSpin")
        self.typography_line_spacing_spin.setRange(90, 180)
        self.typography_line_spacing_spin.setSuffix(" %")
        layout.addWidget(self.typography_line_spacing_slider)
        layout.addWidget(self.typography_line_spacing_spin)

        layout.addWidget(QLabel("Тема:"))
        self.typography_theme_combo = QComboBox()
        self.typography_theme_combo.setObjectName("readerThemeCombo")
        self.typography_theme_combo.addItems(THEMES)
        theme_index = self.typography_theme_combo.findText(
            str(self._config.get("current_theme") or "Dark")
        )
        if theme_index >= 0:
            self.typography_theme_combo.setCurrentIndex(theme_index)
        layout.addWidget(self.typography_theme_combo)

        size = self._config_int("font_size", 14, 8, 40)
        self.typography_size_slider.setValue(size)
        self.typography_size_spin.setValue(size)
        spacing = self._config_int("line_spacing", 120, 90, 180)
        self.typography_line_spacing_slider.setValue(spacing)
        self.typography_line_spacing_spin.setValue(spacing)

        self.typography_font_combo.currentTextChanged.connect(
            self._on_typography_changed
        )
        self.typography_size_slider.valueChanged.connect(self._on_size_slider)
        self.typography_size_spin.valueChanged.connect(self._on_size_spin)
        self.typography_line_spacing_slider.valueChanged.connect(
            self._on_line_spacing_slider
        )
        self.typography_line_spacing_spin.valueChanged.connect(
            self._on_line_spacing_spin
        )
        self.typography_theme_combo.currentTextChanged.connect(self._on_theme_changed)
        return panel

    def _config_int(self, key: str, default: int, low: int, high: int) -> int:
        try:
            value = int(self._config.get(key) or default)
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))

    def _read_typography(self) -> tuple[str, int, int]:
        """Текущая типографика: из панели «Aa», иначе из конфига."""
        if hasattr(self, "typography_font_combo"):
            return (
                self.typography_font_combo.currentText() or "Literata",
                self.typography_size_spin.value(),
                self.typography_line_spacing_spin.value(),
            )
        return (
            str(self._config.get("font_family") or "Literata"),
            self._config_int("font_size", 14, 8, 40),
            self._config_int("line_spacing", 120, 90, 180),
        )

    def _apply_typography(self, save: bool = False) -> None:
        """Применить шрифт/размер/интервал к тексту; при ``save`` — в конфиг."""
        if not hasattr(self, "text_area"):
            return
        family, size, spacing = self._read_typography()
        self.text_area.setFont(QFont(family, size))
        self._apply_line_spacing(spacing)
        if save:
            self._config.set_many(
                {
                    "font_family": family,
                    "font_size": size,
                    "line_spacing": spacing,
                }
            )

    def _apply_line_spacing(self, percent: int) -> None:
        document = self.text_area.document()
        block_format = QTextBlockFormat()
        # ProportionalHeight в Qt задаётся в процентах: 120 == 120 %.
        block_format.setLineHeight(
            float(percent),
            QTextBlockFormat.LineHeightTypes.ProportionalHeight.value,
        )
        cursor = QTextCursor(document)
        block = document.begin()
        while block.isValid():
            cursor.setPosition(block.position())
            cursor.setBlockFormat(block_format)
            block = block.next()

    def _on_typography_changed(self, *_args: object) -> None:
        if self._typography_syncing or not hasattr(self, "text_area"):
            return
        self._apply_typography(save=True)

    def _sync_value(self, widget: QSlider | QSpinBox, value: int) -> None:
        if widget.value() == value:
            return
        self._typography_syncing = True
        try:
            widget.setValue(value)
        finally:
            self._typography_syncing = False

    def _on_size_slider(self, value: int) -> None:
        self._sync_value(self.typography_size_spin, value)
        self._on_typography_changed()

    def _on_size_spin(self, value: int) -> None:
        self._sync_value(self.typography_size_slider, value)
        self._on_typography_changed()

    def _on_line_spacing_slider(self, value: int) -> None:
        self._sync_value(self.typography_line_spacing_spin, value)
        self._on_typography_changed()

    def _on_line_spacing_spin(self, value: int) -> None:
        self._sync_value(self.typography_line_spacing_slider, value)
        self._on_typography_changed()

    def _on_theme_changed(self, theme: str) -> None:
        if theme not in THEMES:
            return
        self._config.set("current_theme", theme)
        self.setStyleSheet(get_stylesheet(theme))
        window = self.window()
        if window is not self and hasattr(window, "apply_theme"):
            window.apply_theme()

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

        self.text_area.setPlainText(f"{chapter.title}\n\n{chapter.content}")
        # Шрифт/интервал применяем после текста: setPlainText сбрасывает
        # форматирование блоков, включая межстрочный интервал.
        self._apply_typography()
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
