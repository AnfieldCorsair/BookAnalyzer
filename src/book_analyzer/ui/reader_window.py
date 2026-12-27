# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Читалка: оглавление, текст главы, поиск, закладки."""

from __future__ import annotations

import logging
import time
import uuid
from bisect import bisect_right
from dataclasses import replace as dataclass_replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPixmap,
    QPointingDevice,
    QShortcut,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.annotations_store import AnnotationStore
from book_analyzer.config import ConfigManager
from book_analyzer.core import (
    DEFAULT_COLOR,
    HIGHLIGHT_COLOR_LABELS,
    HIGHLIGHT_COLORS,
    MAX_QUOTE_LENGTH,
    READING_IDLE_TIMEOUT_SECONDS,
    Annotation,
    BookSearchHit,
    Chapter,
    PasteFilters,
    ReadingSegment,
    ReadingSession,
    apply_paste_filters,
    book_id_for_path,
    chapter_groups,
    chapter_spans,
    chapters_containing,
    create_anchor,
    export_markdown,
    format_reading_time,
    insert_chapter_block,
    parse_iso_datetime,
    reading_pause_end,
    resolve_anchor,
    search_book_page,
    split_chapters,
    unique_copy_path,
    write_book_text,
)
from book_analyzer.reading_store import ReadingStore
from book_analyzer.ui.fonts import (
    ensure_fonts_registered,
    font_families,
    set_combo_font_previews,
)
from book_analyzer.ui.theme import THEMES, get_stylesheet

logger = logging.getLogger(__name__)

# Тело-заглушка неподгруженной главы в ленте: один короткий блок вместо
# всего текста главы; при подгрузке заменяется настоящим содержимым.
_CONTINUOUS_PLACEHOLDER = "· · ·"


def _plural_ru(count: int, forms: tuple[str, str, str]) -> str:
    """Русская plural-форма: forms = (1, 2–4, 5+), напр. («совпадение», …)."""
    if count % 10 == 1 and count % 100 != 11:
        return forms[0]
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return forms[1]
    return forms[2]


# Горячие клавиши читалки (#26): действие -> последовательности по умолчанию
# (PortableText). Пользовательские переопределения — конфиг reader_shortcuts;
# пустой список у действия отключает его, «Сбросить» в настройках возвращает
# дефолты. Редактор живёт в SettingsDialog и импортирует эту карту.
# NB: строки — PortableText-имена Qt (PgDown, Ctrl++): развернутые «PageDown»/
# «Ctrl+Plus» QKeySequence не парсит и даёт пустую последовательность.
READER_SHORTCUT_DEFAULTS: dict[str, list[str]] = {
    "page_forward": ["Space", "PgDown", "Right"],
    "page_backward": ["Shift+Space", "PgUp", "Left"],
    "first_chapter": ["Home"],
    "last_chapter": ["End"],
    "toggle_focus": ["F11"],
    "font_larger": ["Ctrl++", "Ctrl+="],
    "font_smaller": ["Ctrl+-"],
}

READER_SHORTCUT_LABELS: dict[str, str] = {
    "page_forward": "Страница вперёд",
    "page_backward": "Страница назад",
    "first_chapter": "Первая глава",
    "last_chapter": "Последняя глава",
    "toggle_focus": "Фокус-режим",
    "font_larger": "Шрифт крупнее",
    "font_smaller": "Шрифт мельче",
}


def _normalize_sequence_text(text: str) -> str:
    """Последовательность из строки — в каноничный PortableText (или пусто)."""
    sequence = QKeySequence(text)
    return sequence.toString(QKeySequence.SequenceFormat.PortableText)


def _event_sequence_text(key: int, modifiers) -> str:
    """Событие ключа → PortableText для сверки с картой шорткатов."""
    modifier_value = getattr(modifiers, "value", modifiers) or 0
    sequence = QKeySequence(int(key) | int(modifier_value))
    return sequence.toString(QKeySequence.SequenceFormat.PortableText)


def load_reader_shortcuts(config: ConfigManager) -> dict[str, set[str]]:
    """Действие → множество каноничных последовательностей (конфиг поверх дефолтов)."""
    raw = config.get("reader_shortcuts")
    result: dict[str, set[str]] = {}
    for action, defaults in READER_SHORTCUT_DEFAULTS.items():
        configured = raw.get(action) if isinstance(raw, dict) else None
        if isinstance(configured, list):
            values = configured  # пустой список — действие отключено
        else:
            values = defaults
        result[action] = {
            normalized
            for item in values
            if isinstance(item, str)
            for normalized in [_normalize_sequence_text(item)]
            if normalized
        }
    return result


def _now_dt() -> datetime:
    """Текущий момент в локальной зоне (aware) — отметки активности читалки."""
    return datetime.now().astimezone()


def _iso_of(moment: datetime) -> str:
    return moment.isoformat()


def _now_iso() -> str:
    """Локальное время с сохранением смещения зоны в ISO (#25).

    Раньше писалось UTC: сегмент у полуночи локальной времени попадал
    не в тот день журнала. Теперь отметка несёт зону читающего —
    агрегаты без явного tz атрибутируют день по ней же.
    """
    return _iso_of(_now_dt())


def _iso_seconds_between(start: str, end: str) -> float:
    start_dt = parse_iso_datetime(start)
    end_dt = parse_iso_datetime(end)
    if start_dt is None or end_dt is None:
        return 0.0
    return max(0.0, (end_dt - start_dt).total_seconds())


# Цвета выделений по ключам доменной модели (core.annotations).
ANNOTATION_QCOLORS = {
    "yellow": QColor("#d9b23a"),
    "green": QColor("#6a994e"),
    "blue": QColor("#527a9e"),
    "pink": QColor("#bc6c7e"),
}


def _color_icon(color_key: str) -> QIcon:
    """Живой цветной квадратик для меню и списка заметок."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.fillRect(
        pixmap.rect(),
        ANNOTATION_QCOLORS.get(color_key, ANNOTATION_QCOLORS["yellow"]),
    )
    painter.end()
    return QIcon(pixmap)


class ChapterProgressBar(QWidget):
    """Прогресс книги сегментами по главам; клик по сегменту — переход.

    Книги с сотнями глав рисуются группами (``chapter_groups``: до 200 глав
    каждая своя, дальше ≤50 отрезков), иначе сегментов больше, чем пикселей
    ширины, а границы пересчитывались на каждый тик прокрутки (perf #9).
    Границы кэшируются по ширине и пересчитываются только при смене весов;
    клик по группе ведёт в её первую главу.
    """

    chapter_clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chapterProgressBar")
        self.setFixedHeight(14)
        self._weights: list[float] = []
        self._groups: list[tuple[int, int]] = []
        self._group_starts: list[int] = []
        self._group_weights: list[float] = []
        self._weight_prefix: list[float] = [0.0]
        self._bounds: list[tuple[int, int]] | None = None
        self._bounds_width = -1
        self._current = 0
        self._fraction = 0.0

    def set_progress(
        self, weights: list[float], current: int, fraction: float
    ) -> None:
        new_weights = [max(0.0, float(w)) for w in weights]
        if new_weights != self._weights:
            self._weights = new_weights
            self._rebuild_groups()
        self._current = current
        self._fraction = max(0.0, min(1.0, fraction))
        self.update()

    def _rebuild_groups(self) -> None:
        self._groups = chapter_groups(len(self._weights)) if self._weights else []
        self._group_starts = [first for first, _last in self._groups]
        prefix = [0.0]
        for weight in self._weights:
            prefix.append(prefix[-1] + weight)
        self._weight_prefix = prefix
        self._group_weights = [
            prefix[last + 1] - prefix[first] for first, last in self._groups
        ]
        self._bounds = None
        self._bounds_width = -1

    @property
    def weights(self) -> list[float]:
        return list(self._weights)

    @property
    def groups(self) -> list[tuple[int, int]]:
        return list(self._groups)

    def _segment_bounds(self) -> list[tuple[int, int]]:
        width = self.width()
        if not self._group_weights or width <= 0:
            return []
        if self._bounds is not None and self._bounds_width == width:
            return self._bounds
        total = self._weight_prefix[-1]
        if total <= 0:
            return []
        bounds = []
        x = 0.0
        for weight in self._group_weights:
            end = x + weight / total * width
            bounds.append((round(x), round(end)))
            x = end
        self._bounds = bounds
        self._bounds_width = width
        return bounds

    def _current_group(self) -> int:
        if not self._groups:
            return -1
        index = bisect_right(self._group_starts, self._current) - 1
        return max(0, min(index, len(self._groups) - 1))

    def _group_done_fraction(self, group_index: int) -> float:
        """Доля прочитанного внутри текущей группы (главы до текущей + доля)."""
        first, last = self._groups[group_index]
        group_weight = self._group_weights[group_index]
        if group_weight <= 0:
            return self._fraction
        current = max(first, min(self._current, last))
        done = (
            self._weight_prefix[current]
            - self._weight_prefix[first]
            + self._fraction * self._weights[current]
        )
        return max(0.0, min(1.0, done / group_weight))

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        bounds = self._segment_bounds()
        if not bounds:
            return
        painter = QPainter(self)
        separator = self.palette().color(QPalette.ColorRole.Window)
        track = QColor(128, 128, 128, 110)
        fill = QColor("#4a90e2")
        y0 = (self.height() - 6) // 2
        current_group = self._current_group()
        for index, (x0, x1) in enumerate(bounds):
            painter.fillRect(x0, y0, max(0, x1 - x0), 6, track)
            if index < current_group:
                painter.fillRect(x0, y0, max(0, x1 - x0), 6, fill)
            elif index == current_group:
                done = round((x1 - x0) * self._group_done_fraction(index))
                painter.fillRect(x0, y0, done, 6, fill)
            if index < len(bounds) - 1:
                painter.fillRect(x1 - 1, y0, 1, 6, separator)
        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        super().mousePressEvent(event)
        bounds = self._segment_bounds()
        if not bounds:
            return
        x = event.position().x()
        ends = [x1 for _x0, x1 in bounds]
        index = bisect_right(ends, x)
        if index >= len(bounds):
            index = len(bounds) - 1
        self.chapter_clicked.emit(self._groups[index][0])

_FILTER_SPECS: tuple[tuple[str, str], ...] = (
    ("join_hyphen_breaks", "Склеивать слова, разорванные переносом с дефисом"),
    ("collapse_blank_lines", "Схлопывать пустые строки (оставлять не больше одной)"),
    ("trim_line_ends", "Обрезать пробелы в концах строк"),
    ("normalize_quotes", "Нормализовать кавычки («…», „…“ и апострофы)"),
    ("normalize_dashes", "Нормализовать тире и многоточия"),
)


def _paste_filter_checkboxes(
    filters: PasteFilters, parent: QWidget
) -> dict[str, QCheckBox]:
    boxes: dict[str, QCheckBox] = {}
    for field, label in _FILTER_SPECS:
        box = QCheckBox(label, parent)
        box.setChecked(bool(getattr(filters, field)))
        boxes[field] = box
    return boxes


def _filters_from_checkboxes(boxes: dict[str, QCheckBox]) -> PasteFilters:
    return PasteFilters(
        **{field: boxes[field].isChecked() for field, _label in _FILTER_SPECS}
    )


class _PasteCleanupDialog(QDialog):
    """Галочки очистки для вставки текста из буфера обмена."""

    def __init__(self, filters: PasteFilters, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Вставка с очисткой")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Текст из буфера обмена будет очищен перед вставкой:"))
        self._boxes = _paste_filter_checkboxes(filters, self)
        for box in self._boxes.values():
            layout.addWidget(box)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Вставить")  # type: ignore[union-attr]
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")  # type: ignore[union-attr]
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_filters(self) -> PasteFilters:
        return _filters_from_checkboxes(self._boxes)


class _AddChapterDialog(QDialog):
    """Новая глава: заголовок + опциональная вставка из буфера с очисткой."""

    def __init__(
        self,
        default_title: str,
        clipboard_ready: bool,
        filters: PasteFilters,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Новая глава")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Заголовок главы:"))
        self.title_edit = QLineEdit(default_title, self)
        layout.addWidget(self.title_edit)
        self.paste_box = QCheckBox(
            "Вставить текст из буфера обмена (с очисткой)", self
        )
        self.paste_box.setChecked(clipboard_ready)
        layout.addWidget(self.paste_box)
        layout.addWidget(QLabel("Фильтры очистки:"))
        self._boxes = _paste_filter_checkboxes(filters, self)
        for box in self._boxes.values():
            layout.addWidget(box)
        self.paste_box.toggled.connect(self._sync_filters_enabled)
        self._sync_filters_enabled(clipboard_ready)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Добавить")  # type: ignore[union-attr]
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")  # type: ignore[union-attr]
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _sync_filters_enabled(self, enabled: bool) -> None:
        for box in self._boxes.values():
            box.setEnabled(enabled)

    def chapter_title(self) -> str:
        return self.title_edit.text().strip() or "Глава"

    def paste_enabled(self) -> bool:
        return self.paste_box.isChecked()

    def selected_filters(self) -> PasteFilters:
        return _filters_from_checkboxes(self._boxes)


class _SaveBookDialog(QDialog):
    """Сохранение правок: в исходный файл или в размеченную копию («ветку»)."""

    def __init__(self, source: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._source = source
        self.setWindowTitle("Сохранить книгу")
        layout = QVBoxLayout(self)
        self.copy_radio = QRadioButton("Как копию с пометкой (оригинал не трогаем)", self)
        self.copy_radio.setChecked(True)
        layout.addWidget(self.copy_radio)
        self.label_edit = QLineEdit(self._default_label(), self)
        self.label_edit.setPlaceholderText("Пометка ветки, например: редактура 1")
        layout.addWidget(self.label_edit)
        self.overwrite_radio = QRadioButton("В исходный файл (перезаписать)", self)
        layout.addWidget(self.overwrite_radio)
        self.preview_label = QLabel()
        layout.addWidget(self.preview_label)
        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)
        self.copy_radio.toggled.connect(lambda _checked=False: self._refresh_preview())
        self.overwrite_radio.toggled.connect(lambda _checked=False: self._refresh_preview())
        self.label_edit.textChanged.connect(lambda _text="": self._refresh_preview())
        self._refresh_preview()
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Сохранить")  # type: ignore[union-attr]
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")  # type: ignore[union-attr]
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _default_label(self) -> str:
        counter = 1
        while True:
            label = f"правка {counter}"
            # Имя без суффикса-«(2)»: предлагаем первую свободную пометку.
            candidate = self._source.with_name(
                f"{self._source.stem} — {label}{self._source.suffix}"
            )
            if not candidate.exists():
                return label
            counter += 1

    def _refresh_preview(self) -> None:
        if self.copy_radio.isChecked():
            target = unique_copy_path(self._source, self.label_edit.text())
            self.preview_label.setText(f"Файл: {target.name}")
            self.hint_label.setText(
                "Копия рядом с оригиналом; попадёт в библиотеку отдельной карточкой."
            )
            self.label_edit.setEnabled(True)
        else:
            self.preview_label.setText(f"Файл: {self._source.name}")
            self.hint_label.setText(
                "Внимание: хэш книги изменится — закладки по главам и заметки могут сбиться."
            )
            self.label_edit.setEnabled(False)

    def selected_mode(self) -> str:
        return "copy" if self.copy_radio.isChecked() else "overwrite"

    def label_text(self) -> str:
        return self.label_edit.text()


class _AnnotationDialog(QDialog):
    """Заметка к выделению (#56): цитата только для чтения, текст и цвет.

    Цитата не редактируется: аннотация привязана к тексту книги якорем
    (prefix/quote/suffix), правка quote ломала бы поиск фрагмента.
    """

    def __init__(
        self,
        *,
        quote: str,
        note: str = "",
        color: str = DEFAULT_COLOR,
        allow_jump: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Заметка")
        self._jump_requested = False
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel("Цитата:"))
        self.quote_edit = QPlainTextEdit(quote)
        self.quote_edit.setReadOnly(True)
        self.quote_edit.setMaximumHeight(110)
        self.quote_edit.setToolTip("Цитата привязана к тексту книги и не меняется")
        layout.addWidget(self.quote_edit)

        layout.addWidget(QLabel("Текст заметки:"))
        self.note_edit = QPlainTextEdit(note)
        self.note_edit.setMinimumHeight(70)
        layout.addWidget(self.note_edit)

        layout.addWidget(QLabel("Цвет выделения:"))
        colors_row = QHBoxLayout()
        self._color_buttons: dict[str, QPushButton] = {}
        for key in HIGHLIGHT_COLORS:
            button = QPushButton(HIGHLIGHT_COLOR_LABELS.get(key, key))
            button.setCheckable(True)
            button.setIcon(_color_icon(key))
            button.clicked.connect(
                lambda _checked=False, k=key: self._select_color(k)
            )
            self._color_buttons[key] = button
            colors_row.addWidget(button)
        self._select_color(color if color in HIGHLIGHT_COLORS else DEFAULT_COLOR)
        layout.addLayout(colors_row)

        if allow_jump:
            jump_row = QHBoxLayout()
            jump_row.addStretch(1)
            jump_button = QPushButton("Перейти к цитате")
            jump_button.clicked.connect(self._on_jump_clicked)
            jump_row.addWidget(jump_button)
            layout.addLayout(jump_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Сохранить")  # type: ignore[union-attr]
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")  # type: ignore[union-attr]
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _select_color(self, key: str) -> None:
        for name, button in self._color_buttons.items():
            button.setChecked(name == key)

    def _on_jump_clicked(self) -> None:
        self._jump_requested = True
        self.accept()

    @property
    def jump_requested(self) -> bool:
        """True, если диалог закрыли кнопкой «Перейти к цитате»."""
        return self._jump_requested

    def note_text(self) -> str:
        return self.note_edit.toPlainText()

    def color_key(self) -> str:
        for name, button in self._color_buttons.items():
            if button.isChecked():
                return name
        return DEFAULT_COLOR


class ReaderWindow(QWidget):
    """Читалка одной книги внутри главного окна (главы — ``core.split_chapters``).

    Режимы: по главам (`chapters`) и непрерывная лента (`continuous`);
    оглавление — выдвижная панель, текст — центрированная колонка.
    """

    back_requested = Signal()
    text_saved = Signal(str)  # правки книги записаны в файл (путь) — главное окно перечитает

    def __init__(
        self,
        parent: QWidget | None,
        text: str,
        config: ConfigManager,
        filepath: str | None = None,
        start_chapter: int = 0,
        start_yview: float = 0.0,
        *,
        chapters: list[Chapter] | None = None,
        chapter_spans: list[tuple[int, int]] | tuple[tuple[int, int], ...] | None = None,
        reading_store: ReadingStore | None = None,
        book_title: str = "",
        book_author: str = "",
        book_format: str = "",
    ) -> None:
        super().__init__(parent)
        self._config = config
        ensure_fonts_registered(config)
        self._filepath = filepath
        self._reading_store = reading_store
        # Название/автор из LoadedBook (#25): журнал пишет их, а не имя файла.
        self._book_title = book_title
        self._book_author = book_author
        self._book_format = book_format
        self._full_text = text
        self._chapter_options = config.chapter_options()
        # EPUB приносит главы готовыми (по spine); .txt режется по настройкам оглавления.
        self._chapters: list[Chapter] = (
            list(chapters)
            if chapters
            else split_chapters(
                text,
                self._chapter_options["keyword"],
                intro_title="Вступление / Без названия",
                empty_title="Весь текст / Без глав",
                mode=self._chapter_options["mode"],
                pattern=self._chapter_options["pattern"],
            )
        )
        # Устойчивые идентификаторы: книга — хэш содержимого, главы —
        # chapter_id источника (EPUB spine href; у .txt — txt:<заголовок>#<номер>).
        self._book_id = book_id_for_path(filepath) if filepath else ""
        self._extraction_spans = (
            list(chapter_spans)
            if chapter_spans and len(chapter_spans) == len(self._chapters)
            else None
        )
        self._chapter_ids: list[str] = [c.chapter_id for c in self._chapters]
        # Словарь id -> индекс (perf #10): раньше _effective_chapter_index
        # делал list.index() на каждую аннотацию — O(глав) на заметку.
        # Первое вхождение выигрывает, как у list.index.
        self._chapter_id_to_index: dict[str, int] = {}
        for _index, _chapter_id in enumerate(self._chapter_ids):
            self._chapter_id_to_index.setdefault(_chapter_id, _index)
        self._current_index = 0
        self._editing = False
        self._edit_return_index = 0
        self._edit_return_fraction = 0.0
        self._loading = False
        self._typography_syncing = False
        # Дебаунс сохранения типографики/скорости (P0-7): на тик слайдера —
        # только живой превью-рендер, запись в конфиг — одна на жест, через
        # 250 мс после последнего тика (или при уходе со страницы).
        self._typography_save_timer = QTimer(self)
        self._typography_save_timer.setSingleShot(True)
        self._typography_save_timer.setInterval(250)
        self._typography_save_timer.timeout.connect(self._flush_pending_settings)
        self._pending_typography_save = False
        self._pending_aux_save = False
        self._highlight_selections: list[QTextEdit.ExtraSelection] = []
        self._search_hits: list[BookSearchHit] = []
        self._search_total = 0
        self._search_shown = 0
        self._last_search: tuple[str, bool, bool] | None = None
        self._search_spans: list[tuple[int, int]] | None = None
        self._reading_mode = (
            "continuous" if str(config.get("reading_mode") or "") == "continuous" else "chapters"
        )
        self._continuous_built = False
        # Главы, чьё тело уже вставлено в ленту вместо заглушки (волна #15).
        self._loaded_chapters: set[int] = set()
        self._heading_blocks: list[int] = []
        self._focus_mode = False
        self._chapter_words = [len(c.content.split()) for c in self._chapters]
        self._total_words = sum(self._chapter_words)
        # Веса сегментов прогресс-бара не меняются за жизнь окна: раньше
        # _update_progress пересобирал список на каждый тик прокрутки.
        self._progress_weights = [float(max(1, w)) for w in self._chapter_words]
        self._chapter_word_offsets: list[int] = []
        _running_offset = 0
        for _chapter_len in self._chapter_words:
            self._chapter_word_offsets.append(_running_offset)
            _running_offset += _chapter_len
        # Журнал чтения: сегмент открывается в load_chapter, сессия пишется
        # один раз при уходе со страницы (см. _finish_reading_session).
        # Pause-aware (бета): простой дольше READING_IDLE_TIMEOUT_SECONDS или
        # неактивное окно закрывают сегмент паузой — открытая книга, от которой
        # отошли, в «активное время» не попадет (см. _on_reading_idle_tick).
        self._session_started_at = _now_iso()
        self._session_segments: list[ReadingSegment] = []
        self._segment_chapter: int | None = None
        self._segment_started_at = ""
        self._segment_word_from = 0
        self._session_recorded = False
        self._last_activity_at = _now_dt()
        self._reading_paused = False
        self._window_was_active = False
        # Удобства чтения (волна E): автопрокрутка, клик-зоны, бесшовные главы.
        self._autoscroll_speed = self._config_int("autoscroll_speed", 120, 20, 600)
        self._autoscroll_last_tick: float | None = None
        self._autoscroll_remainder = 0.0
        self._shortcuts = load_reader_shortcuts(config)
        _click_zones_raw = self._config.get("click_zones")
        self._click_zones_enabled = True if _click_zones_raw is None else bool(_click_zones_raw)
        self._click_zone_percent = self._config_int("click_zone_percent", 30, 5, 45)
        self._mouse_pressed = False
        self._click_press: tuple[float, float, float] | None = None
        self._autoscroll_timer = QTimer(self)
        self._autoscroll_timer.setInterval(50)
        self._autoscroll_timer.timeout.connect(self._on_autoscroll_tick)
        # Периодическая проверка простоя для pause-aware журнала чтения.
        self._read_idle_timer = QTimer(self)
        self._read_idle_timer.setInterval(2000)
        self._read_idle_timer.timeout.connect(self._on_reading_idle_tick)
        self._read_idle_timer.start()
        self._annotations = AnnotationStore(
            config.annotations_path, config.undo_journal_path
        )
        # Кэш разрешённых позиций цитат: id -> ((глава, цитата, prefix, suffix), (start, end)|None).
        # Отпечаток в ключе сам инвалидирует запись при изменении аннотации.
        self._anchor_cache: dict[
            str, tuple[tuple[int, str, str, str, str], tuple[int, int] | None]
        ] = {}
        self._segment_offsets: list[int] = []

        self.setObjectName("readerWindow")
        self._build_ui()
        self._build_shortcuts()

        # Оглавление: сотни микроглав сворачиваются в группы (как таблицы
        # в аналитике), иначе список из тысячи строк нечитаем. Сами главы
        # не склеиваются — строка группы открывает её первую главу.
        self._toc_groups = chapter_groups(len(self._chapters))
        self._toc_row_for_chapter: list[int] = []
        for row, (first, last) in enumerate(self._toc_groups):
            title = self._chapters[first].title
            if last > first:
                title += f" (+{last - first})"
            self.chapter_list.addItem(title)
            self._toc_row_for_chapter.extend([row] * (last - first + 1))
        self.load_chapter(start_chapter, start_yview)

    def _toc_row(self, chapter_index: int) -> int:
        """Строка оглавления для главы (при группировке — строка её группы)."""
        rows = getattr(self, "_toc_row_for_chapter", None)
        if rows is not None and 0 <= chapter_index < len(rows):
            return rows[chapter_index]
        return chapter_index

    # --- UI -----------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("readerSplitter")
        root.addWidget(splitter)
        self.splitter = splitter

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
        # Тихая читалка: оглавление выдвижное, по умолчанию спрятано.
        self.toc_pane = left
        left.setObjectName("tocPane")
        left.setVisible(False)

        right = QWidget()
        right_layout = QVBoxLayout(right)

        self.toolbar_widget = QWidget()
        self.toolbar_widget.setObjectName("readerToolbar")
        toolbar = QHBoxLayout(self.toolbar_widget)
        toolbar.setContentsMargins(0, 0, 0, 0)
        self.back_button = QPushButton("← Книги")
        self.back_button.setObjectName("backToHomeButton")
        self.back_button.clicked.connect(self._on_back_clicked)
        toolbar.addWidget(self.back_button)
        self.toc_toggle_button = QPushButton("Оглавление")
        self.toc_toggle_button.setObjectName("tocToggleButton")
        self.toc_toggle_button.setCheckable(True)
        self.toc_toggle_button.toggled.connect(self._set_toc_visible)
        toolbar.addWidget(self.toc_toggle_button)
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
        self.search_case_box = QCheckBox("Регистр")
        self.search_case_box.setObjectName("searchCaseBox")
        self.search_case_box.setToolTip("Учитывать регистр букв при поиске везде")
        toolbar.addWidget(self.search_case_box)
        self.search_whole_word_box = QCheckBox("Целиком")
        self.search_whole_word_box.setObjectName("searchWholeWordBox")
        self.search_whole_word_box.setToolTip("Совпадение только целым словом")
        toolbar.addWidget(self.search_whole_word_box)
        self.search_clear_button = QPushButton("Очистить")
        self.search_clear_button.setObjectName("searchClearButton")
        self.search_clear_button.setToolTip(
            "Сбросить запрос поиска и забыть его для этой книги"
        )
        self.search_clear_button.clicked.connect(self._clear_search_memory)
        toolbar.addWidget(self.search_clear_button)
        toolbar.addStretch()
        self.continuous_mode_button = QPushButton("Лента")
        self.continuous_mode_button.setObjectName("continuousModeButton")
        self.continuous_mode_button.setToolTip("Непрерывный режим: все главы подряд одним текстом")
        self.continuous_mode_button.setCheckable(True)
        self.continuous_mode_button.setChecked(self._reading_mode == "continuous")
        self.continuous_mode_button.toggled.connect(self._on_continuous_toggled)
        toolbar.addWidget(self.continuous_mode_button)
        self.autoscroll_button = QPushButton("Авто")
        self.autoscroll_button.setObjectName("autoscrollButton")
        self.autoscroll_button.setToolTip("Автопрокрутка с заданной скоростью (панель Aa)")
        self.autoscroll_button.setCheckable(True)
        self.autoscroll_button.toggled.connect(self._on_autoscroll_toggled)
        toolbar.addWidget(self.autoscroll_button)
        self.focus_mode_button = QPushButton("Фокус")
        self.focus_mode_button.setObjectName("focusModeButton")
        self.focus_mode_button.setToolTip("Скрыть кнопки и оглавление (Esc — выход, F11 — переключатель)")
        self.focus_mode_button.clicked.connect(lambda: self._set_focus_mode(True))
        toolbar.addWidget(self.focus_mode_button)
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
        self.annotations_button = QPushButton("Заметки")
        self.annotations_button.setObjectName("annotationsButton")
        self.annotations_button.setToolTip("Заметки и выделения книги")
        self.annotations_button.setCheckable(True)
        self.annotations_button.toggled.connect(self._set_annotations_pane_visible)
        toolbar.addWidget(self.annotations_button)
        # Режим редактирования текста (.txt/.md): виден только у редактируемых книг.
        self.edit_button = QPushButton("Редактировать")
        self.edit_button.setObjectName("editModeButton")
        self.edit_button.setToolTip(
            "Редактировать текст книги: правки, новые главы, вставка из буфера с очисткой"
        )
        self.edit_button.setCheckable(True)
        self.edit_button.setVisible(self._can_edit_text())
        self.edit_button.toggled.connect(self._set_edit_mode)
        toolbar.addWidget(self.edit_button)
        right_layout.addWidget(self.toolbar_widget)

        self.typography_panel = self._build_typography_panel()
        self.typography_panel.setVisible(False)
        self.typography_button.toggled.connect(self.typography_panel.setVisible)
        right_layout.addWidget(self.typography_panel)

        self.edit_panel = self._build_edit_panel()
        right_layout.addWidget(self.edit_panel)

        # Панель глубокого поиска по всей книге (кнопка «Везде»): совпадения
        # сгруппированы по главам, клик прыгает к точному месту.
        self.search_results_panel = QWidget()
        self.search_results_panel.setObjectName("searchResultsPanel")
        search_panel_layout = QVBoxLayout(self.search_results_panel)
        search_panel_layout.setContentsMargins(0, 0, 0, 0)
        search_header = QHBoxLayout()
        self.search_summary_label = QLabel()
        self.search_summary_label.setObjectName("searchSummaryLabel")
        search_header.addWidget(self.search_summary_label)
        search_header.addStretch()
        self.search_close_button = QPushButton("Скрыть")
        self.search_close_button.setObjectName("searchCloseButton")
        self.search_close_button.clicked.connect(
            lambda: self.search_results_panel.setVisible(False)
        )
        search_header.addWidget(self.search_close_button)
        search_panel_layout.addLayout(search_header)
        self.search_results_list = QListWidget()
        self.search_results_list.setObjectName("searchResultsList")
        self.search_results_list.setMaximumHeight(190)
        self.search_results_list.itemClicked.connect(self._on_search_result_clicked)
        search_panel_layout.addWidget(self.search_results_list)
        self.search_more_button = QPushButton("Показать ещё")
        self.search_more_button.setObjectName("searchMoreButton")
        self.search_more_button.setVisible(False)
        self.search_more_button.clicked.connect(self._load_next_search_page)
        search_panel_layout.addWidget(self.search_more_button)
        self.search_results_panel.setVisible(False)
        right_layout.addWidget(self.search_results_panel)
        # Запрос глобального поиска вспоминается для этой книги (#22:
        # память по книге; legacy-глобальный — только fallback).
        saved_search = self._saved_search_for_book()
        if saved_search.get("query"):
            self.search_edit.setText(str(saved_search["query"]))
        self.search_case_box.setChecked(bool(saved_search.get("case")))
        self.search_whole_word_box.setChecked(bool(saved_search.get("whole_word")))

        self.text_area = QTextEdit()
        self.text_area.setObjectName("readerText")
        self.text_area.setReadOnly(True)
        self.text_area.installEventFilter(self)
        self.text_area.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.text_area.customContextMenuRequested.connect(
            self._on_text_context_menu
        )
        self.text_area.verticalScrollBar().valueChanged.connect(
            self._on_scroll_changed
        )
        self._apply_typography()
        right_layout.addWidget(self.text_area)

        self.progress_widget = QWidget()
        self.progress_widget.setObjectName("readerProgressRow")
        progress_layout = QHBoxLayout(self.progress_widget)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        self.progress_bar = ChapterProgressBar()
        self.progress_bar.chapter_clicked.connect(self._on_progress_clicked)
        progress_layout.addWidget(self.progress_bar, 1)
        self.remaining_time_label = QLabel("")
        self.remaining_time_label.setObjectName("remainingTimeLabel")
        progress_layout.addWidget(self.remaining_time_label)
        right_layout.addWidget(self.progress_widget)

        self.nav_widget = QWidget()
        self.nav_widget.setObjectName("readerNav")
        nav = QHBoxLayout(self.nav_widget)
        nav.setContentsMargins(0, 0, 0, 0)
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
        right_layout.addWidget(self.nav_widget)

        splitter.addWidget(right)

        self.annotations_pane = self._build_annotations_pane()
        self.annotations_pane.setVisible(False)
        splitter.addWidget(self.annotations_pane)
        splitter.setSizes([0, 1000, 0])

    def _build_shortcuts(self) -> None:
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.activated.connect(self._escape_shortcut_activated)
        # Фокус-режим — из настраиваемой карты (#26): по одному QShortcut на
        # последовательность действия (работает и при фокусе на кнопках).
        for sequence_text in sorted(self._shortcuts.get("toggle_focus", ())):
            toggle = QShortcut(QKeySequence(sequence_text), self)
            toggle.activated.connect(self._toggle_focus_shortcut_activated)
        undo = QShortcut(QKeySequence.StandardKey.Undo, self)
        undo.activated.connect(self._undo_shortcut_activated)
        redo = QShortcut(QKeySequence.StandardKey.Redo, self)
        redo.activated.connect(self._redo_shortcut_activated)

    def _input_has_focus(self) -> bool:
        """Фокус в поле ввода (не в тексте книги) — горячие клавиши не трогаем (#26)."""
        focus = self.focusWidget()
        if focus is None or focus is self.text_area:
            return False
        if isinstance(focus, QLineEdit):
            return True
        return isinstance(focus, QTextEdit) and not focus.isReadOnly()

    def _escape_shortcut_activated(self) -> None:
        # В поле ввода Escape — его собственный (снять выделение/отмену),
        # фокус-режим покидаем только когда ввод не в фокусе.
        if self._input_has_focus() and not self._focus_mode:
            return
        self._set_focus_mode(False)

    def _toggle_focus_shortcut_activated(self) -> None:
        if not self._input_has_focus():
            self._toggle_focus_mode()

    def _undo_redo_shortcut_allowed(self) -> bool:
        """Ctrl+Z в поле ввода — его собственная отмена текста, не заметок."""
        return not self._input_has_focus()

    def _undo_shortcut_activated(self) -> None:
        if self._undo_redo_shortcut_allowed():
            self.undo_last_annotation_action()

    def _redo_shortcut_activated(self) -> None:
        if self._undo_redo_shortcut_allowed():
            self.redo_last_annotation_action()

    def _set_toc_visible(self, visible: bool) -> None:
        self.toc_pane.setVisible(visible)
        self._update_splitter_sizes()

    def _set_annotations_pane_visible(self, visible: bool) -> None:
        self.annotations_pane.setVisible(visible)
        if visible:
            self._refresh_annotations_list()
        self._update_splitter_sizes()

    def _update_splitter_sizes(self) -> None:
        toc_w = 250 if self.toc_toggle_button.isChecked() else 0
        ann_w = 320 if self.annotations_button.isChecked() else 0
        rest = max(0, self.width() - toc_w - ann_w)
        self.splitter.setSizes([toc_w, rest, ann_w])

    def _update_text_column(self) -> None:
        """Центрированная колонка текста ~68 знаков: ширина документа + поля."""
        text_area = getattr(self, "text_area", None)
        if text_area is None:
            return
        width = text_area.width()
        if width <= 0:
            return
        char_width = QFontMetrics(text_area.font()).averageCharWidth() or 8
        scrollbar_w = text_area.verticalScrollBar().width() or 12
        available = width - 24 - scrollbar_w
        column = int(min(char_width * 68, available)) if available > 200 else available
        column = max(120, column)
        side = max(0, (width - column - scrollbar_w) // 2)
        text_area.setViewportMargins(side, 0, side, 0)
        document = text_area.document()
        if abs(document.textWidth() - column) > 1:
            document.setTextWidth(float(column))

    def resizeEvent(self, event: object) -> None:
        super().resizeEvent(event)  # type: ignore[arg-type]
        self._update_text_column()

    # --- Журнал чтения (сессии и сегменты по главам) --------------------------

    def _word_offset_at(self, chapter_index: int, fraction: float) -> int:
        """Абсолютная позиция в книге (слова): начало главы + доля внутри неё."""
        if not 0 <= chapter_index < len(self._chapter_words):
            return 0
        clamped = max(0.0, min(1.0, fraction))
        return self._chapter_word_offsets[chapter_index] + round(
            clamped * self._chapter_words[chapter_index]
        )

    def _close_reading_segment(self, now: str) -> None:
        if self._segment_chapter is None:
            return
        word_to = max(
            self._segment_word_from,
            self._word_offset_at(self._segment_chapter, self._current_fraction()),
        )
        seconds = _iso_seconds_between(self._segment_started_at, now)
        if seconds >= 1 or word_to > self._segment_word_from:
            self._session_segments.append(
                ReadingSegment(
                    chapter_index=self._segment_chapter,
                    started_at=self._segment_started_at,
                    ended_at=now,
                    word_from=self._segment_word_from,
                    word_to=word_to,
                )
            )
        self._segment_chapter = None

    def _note_reading_activity(self) -> None:
        """Пользователь что-то сделал в читалке (бета: pause-aware журнал).

        Обновляет отметку активности; если сегмент стоял на паузе —
        открывает новый сегмент с текущей позиции (время паузы между
        сегментами в активное время не попадает).
        """
        now_dt = _now_dt()
        self._last_activity_at = now_dt
        if (
            getattr(self, "_reading_store", None) is None
            or not self._filepath
            or self._session_recorded
            or not getattr(self, "_reading_paused", False)
        ):
            return
        self._reading_paused = False
        effective = (
            self._current_index
            if 0 <= self._current_index < len(self._chapters)
            else 0
        )
        self._segment_chapter = effective
        self._segment_started_at = _iso_of(now_dt)
        self._segment_word_from = self._word_offset_at(
            effective, self._current_fraction()
        )

    def _pause_reading_segment(self, now_dt: datetime) -> None:
        """Закрыть сегмент паузой: конец — не позже last_activity + тайм-аут."""
        if getattr(self, "_session_recorded", True) or (
            getattr(self, "_segment_chapter", None) is None
        ):
            return
        end_dt = reading_pause_end(self._last_activity_at, now_dt)
        self._close_reading_segment(_iso_of(end_dt))
        self._reading_paused = True

    def _on_reading_idle_tick(self) -> None:
        """Проверка простоя: тайм-аут без действий или неактивное окно — пауза."""
        if (
            self._reading_store is None
            or self._session_recorded
            or self._segment_chapter is None
            or not self.isVisible()
        ):
            return
        now_dt = _now_dt()
        if self.isActiveWindow():
            self._window_was_active = True
        elif self._window_was_active:
            # Окно ушло в фон: дальше не читают. (Флаг защищает тесты и
            # старт без активации: пауза по неактивности — только если
            # окно вообще было активным; тайм-аут ниже работает всегда.)
            self._pause_reading_segment(now_dt)
            return
        idle_for = (now_dt - self._last_activity_at).total_seconds()
        if idle_for >= READING_IDLE_TIMEOUT_SECONDS:
            self._pause_reading_segment(now_dt)

    def _note_reading_chapter(self, index: int, fraction: float) -> None:
        """Смена главы в load_chapter открывает новый сегмент сессии чтения."""
        if self._reading_store is None or not self._filepath or self._session_recorded:
            return
        effective = index if 0 <= index < len(self._chapters) else 0
        now_dt = _now_dt()
        self._last_activity_at = now_dt  # смена главы — тоже активность
        self._reading_paused = False
        if self._segment_chapter == effective:
            return
        now = _iso_of(now_dt)
        self._close_reading_segment(now)
        self._segment_chapter = effective
        self._segment_started_at = now
        self._segment_word_from = self._word_offset_at(effective, fraction)

    def _finish_reading_session(self) -> None:
        """Уход со страницы: закрыть сегмент и один раз записать сессию в журнал."""
        if self._session_recorded:
            return
        self._session_recorded = True
        idle_timer = getattr(self, "_read_idle_timer", None)
        if idle_timer is not None:
            idle_timer.stop()
        if self._reading_store is None or not self._filepath:
            return
        now = _now_iso()
        self._close_reading_segment(now)
        total_words = sum(segment.words_read for segment in self._session_segments)
        total_seconds = _iso_seconds_between(self._session_started_at, now)
        if total_seconds < 5 and total_words == 0:
            return  # случайное открытие-закрытие следов в журнале не оставляет
        session = ReadingSession(
            id=uuid.uuid4().hex[:16],
            book_id=self._book_id,
            path=self._filepath,
            title=self._book_title or Path(self._filepath).stem,
            author=self._book_author,
            started_at=self._session_started_at,
            ended_at=now,
            book_words=self._total_words,
            chapter_count=len(self._chapters),
            segments=tuple(self._session_segments),
        )
        if not self._reading_store.append_session(session):
            logger.warning(
                "Сессия чтения не записана: %s", self._reading_store.last_save_error
            )

    def hideEvent(self, event: object) -> None:
        # Ушли с страницы читалки (домой/закрыли окно) — позиция сохранена.
        self._flush_pending_settings()  # хвост дебаунса типографики не теряем
        self.save_bookmark()
        self._finish_reading_session()
        if getattr(self, "autoscroll_button", None) is not None and (
            self.autoscroll_button.isChecked()
        ):
            self.autoscroll_button.setChecked(False)
        super().hideEvent(event)  # type: ignore[arg-type]

    # --- Удобства чтения: страницы, автопрокрутка, клик-зоны (волна E) ---------

    def _page_step(self) -> int:
        bar = self.text_area.verticalScrollBar()
        return bar.pageStep() or max(1, self.text_area.viewport().height())

    def _page_forward(self) -> bool:
        """Страница вперёд; в режиме глав на конце — следующая глава. False = конец книги."""
        bar = self.text_area.verticalScrollBar()
        if bar.value() >= bar.maximum():
            if self._is_continuous():
                if not self._materialize_next_unloaded(1):
                    return False
            elif self._current_index < len(self._chapters) - 1:
                self.load_chapter(self._current_index + 1)
                return True
            else:
                return False
        bar.setValue(min(bar.maximum(), bar.value() + self._page_step()))
        return True

    def _page_backward(self) -> bool:
        """Страница назад; в режиме глав на начале — предыдущая глава (её конец)."""
        bar = self.text_area.verticalScrollBar()
        if bar.value() <= bar.minimum():
            if self._is_continuous():
                if not self._materialize_next_unloaded(-1):
                    return False
            elif self._current_index > 0:
                self.load_chapter(self._current_index - 1, 1.0)
                return True
            else:
                return False
        bar.setValue(max(bar.minimum(), bar.value() - self._page_step()))
        return True

    def _handle_reading_key(self, key: int, modifiers) -> bool:
        """Клавиатура чтения по настраиваемой карте шорткатов (#26)."""
        sequence = _event_sequence_text(key, modifiers)
        if not sequence:
            return False
        if sequence in self._shortcuts["font_larger"]:
            self.typography_size_spin.setValue(self.typography_size_spin.value() + 1)
            return True
        if sequence in self._shortcuts["font_smaller"]:
            self.typography_size_spin.setValue(self.typography_size_spin.value() - 1)
            return True
        if sequence in self._shortcuts["toggle_focus"]:
            self._toggle_focus_mode()
            return True
        if sequence in self._shortcuts["first_chapter"]:
            self.load_chapter(0)
            return True
        if sequence in self._shortcuts["last_chapter"]:
            self.load_chapter(len(self._chapters) - 1)
            return True
        if sequence in self._shortcuts["page_forward"]:
            self._page_forward()
            return True
        if sequence in self._shortcuts["page_backward"]:
            self._page_backward()
            return True
        return False

    def _handle_seamless_wheel(self, event) -> bool:
        """Колесо за краем — бесшовный переход: главы (режим глав) или
        догрузка следующей главы ленты за видимой областью (#26)."""
        delta = event.angleDelta().y()
        bar = self.text_area.verticalScrollBar()
        if self._is_continuous():
            if delta < 0 and bar.value() >= bar.maximum():
                return self._materialize_next_unloaded(1)
            if delta > 0 and bar.value() <= bar.minimum():
                return self._materialize_next_unloaded(-1)
            return False
        if (
            delta < 0
            and bar.value() >= bar.maximum()
            and self._current_index < len(self._chapters) - 1
        ):
            self.load_chapter(self._current_index + 1)
            return True
        if (
            delta > 0
            and bar.value() <= bar.minimum()
            and self._current_index > 0
        ):
            self.load_chapter(self._current_index - 1, 1.0)
            return True
        return False

    def _is_touch_pointer_event(self, event) -> bool:
        """Событие пришло с сенсорного экрана (мышь с тача — не клик-зона, #26)."""
        try:
            device_type = None
            device = getattr(event, "device", None)
            if callable(device):
                pointing = device()
                if pointing is not None:
                    device_type = pointing.type()
            if device_type is None:
                legacy = getattr(event, "deviceType", None)
                if callable(legacy):
                    device_type = legacy()
            return device_type == QPointingDevice.DeviceType.TouchScreen
        except Exception:  # noqa: BLE001 - чужой объект события не должен ронять фильтр
            return False

    def _handle_click_zone(self, event) -> bool:
        """Короткий клик у краёв текста — страница; перетаскивание не трогаем."""
        if not self._click_zones_enabled or self._click_press is None:
            self._click_press = None
            return False
        start_x, start_y, started = self._click_press
        self._click_press = None
        position = event.position()
        moved = abs(position.x() - start_x) + abs(position.y() - start_y)
        if moved > 6 or time.monotonic() - started > 0.5:
            return False
        width = self.text_area.viewport().width()
        zone = width * self._click_zone_percent / 100
        if position.x() < zone:
            self._page_backward()
            return True
        if position.x() > width - zone:
            self._page_forward()
            return True
        return False

    def _start_autoscroll(self) -> None:
        """Запустить таймер автопрокрутки с чистого отсчёта дельты (#26)."""
        self._autoscroll_last_tick = time.monotonic()
        self._autoscroll_remainder = 0.0
        self._autoscroll_timer.start()

    def _stop_autoscroll(self) -> None:
        self._autoscroll_timer.stop()
        self._autoscroll_last_tick = None
        self._autoscroll_remainder = 0.0

    def _on_autoscroll_toggled(self, checked: bool) -> None:
        if checked:
            self._start_autoscroll()
        else:
            self._stop_autoscroll()

    def _on_autoscroll_tick(self) -> None:
        if not self.autoscroll_button.isChecked():
            self._stop_autoscroll()
            return
        # Дельта по фактическому времени (#26): таймер может опаздывать на
        # загруженной системе, и шаг обязан соответствовать прошедшему,
        # а не номинальному интервалу. Время паузы (мышь/скроллбар) в шаг
        # не попадает: отметка обновляется и при пропущенном тике.
        now = time.monotonic()
        elapsed = 0.0
        if self._autoscroll_last_tick is not None:
            elapsed = max(0.0, now - self._autoscroll_last_tick)
        self._autoscroll_last_tick = now
        if self._mouse_pressed or self.text_area.verticalScrollBar().isSliderDown():
            return  # пользователь держит текст/скроллбар — не мешаем
        if not self.isActiveWindow():
            # Пауза при потере фокуса (#26): таймер гасим, кнопка остаётся
            # включённой — changeEvent перезапустит при возврате фокуса.
            self._autoscroll_timer.stop()
            self._autoscroll_last_tick = None
            self._autoscroll_remainder = 0.0
            return
        self._note_reading_activity()  # текст едет — пользователь читает
        bar = self.text_area.verticalScrollBar()
        if bar.value() >= bar.maximum():
            if not self._page_forward():  # конец книги — автопрокрутку гасим
                self.autoscroll_button.setChecked(False)
            return
        self._autoscroll_remainder += self._autoscroll_speed * elapsed
        step = int(self._autoscroll_remainder)
        self._autoscroll_remainder -= step
        if step:
            bar.setValue(min(bar.maximum(), bar.value() + step))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.ActivationChange:
            if self.isActiveWindow():
                self._window_was_active = True
                self._note_reading_activity()  # вернули фокус — читаем снова
            elif getattr(self, "_window_was_active", False):
                self._pause_reading_segment(_now_dt())
            # Фокус вернулся на окно при включённой автопрокрутке — продолжить
            # с чистого отсчёта дельты (пауза на потерю фокуса, #26).
            if (
                getattr(self, "autoscroll_button", None) is not None
                and self.autoscroll_button.isChecked()
                and self.isActiveWindow()
                and not self._autoscroll_timer.isActive()
            ):
                self._start_autoscroll()
        super().changeEvent(event)

    def _on_autoscroll_speed_changed(self, value: int) -> None:
        self._autoscroll_speed = value
        self.autoscroll_speed_label.setText(f"{value} px/s")
        self._pending_aux_save = True
        self._typography_save_timer.start()

    def _on_click_zones_toggled(self, checked: bool) -> None:
        self._click_zones_enabled = checked
        self._config.set("click_zones", checked)

    def _on_click_zone_width_changed(self, value: int) -> None:
        self._click_zone_percent = value
        self.click_zone_width_label.setText(f"{value}%")
        self._pending_aux_save = True
        self._typography_save_timer.start()

    def eventFilter(self, obj: object, event: object) -> bool:
        if obj is getattr(self, "text_area", None):
            event_type = event.type()
            if event_type in (
                QEvent.Type.KeyPress,
                QEvent.Type.Wheel,
                QEvent.Type.MouseButtonPress,
            ):
                self._note_reading_activity()
            if event_type == QEvent.Type.KeyPress:
                if obj is not self.text_area and self._input_has_focus():
                    return False  # печатаем в поле — клавиши принадлежат ему
                key = event.key()  # type: ignore[attr-defined]
                modifiers = event.modifiers()  # type: ignore[attr-defined]
                if key == Qt.Key.Key_Escape and self._focus_mode:
                    self._set_focus_mode(False)
                    return True
                if self._handle_reading_key(key, modifiers):
                    return True
            elif event_type == QEvent.Type.Wheel:
                if self._handle_seamless_wheel(event):  # type: ignore[arg-type]
                    return True
            elif event_type == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton:  # type: ignore[attr-defined]
                    self._mouse_pressed = True
                    if self._is_touch_pointer_event(event):
                        # Сенсорное нажатие клик-зону не запускает (#26):
                        # пальцем листают свайпом, а не краевыми кликами.
                        self._click_press = None
                    else:
                        position = event.position()  # type: ignore[attr-defined]
                        self._click_press = (position.x(), position.y(), time.monotonic())
            elif event_type == QEvent.Type.MouseButtonRelease and (
                event.button() == Qt.MouseButton.LeftButton  # type: ignore[attr-defined]
            ):
                self._mouse_pressed = False
                if self._handle_click_zone(event):  # type: ignore[arg-type]
                    return True
        return super().eventFilter(obj, event)  # type: ignore[arg-type]

    def _set_focus_mode(self, on: bool) -> None:
        if on == self._focus_mode:
            return
        self._focus_mode = on
        self.toolbar_widget.setVisible(not on)
        self.nav_widget.setVisible(not on)
        self.progress_widget.setVisible(not on)
        if on:
            self.typography_panel.setVisible(False)
            self.toc_toggle_button.setChecked(False)
            self.annotations_button.setChecked(False)
        else:
            self.typography_panel.setVisible(self.typography_button.isChecked())

    def _toggle_focus_mode(self) -> None:
        self._set_focus_mode(not self._focus_mode)

    @property
    def focus_mode(self) -> bool:
        return self._focus_mode

    # --- Заметки и выделения -----------------------------------------------------

    def _build_annotations_pane(self) -> QWidget:
        pane = QWidget()
        pane.setObjectName("annotationsPane")
        layout = QVBoxLayout(pane)
        title = QLabel("Заметки и выделения")
        title.setObjectName("annotationsTitle")
        layout.addWidget(title)
        self.annotations_search_edit = QLineEdit()
        self.annotations_search_edit.setObjectName("annotationsSearchEdit")
        self.annotations_search_edit.setPlaceholderText("Поиск по цитате и заметке…")
        self.annotations_search_edit.setClearButtonEnabled(True)
        self.annotations_search_edit.textChanged.connect(
            lambda _text: self._refresh_annotations_list()
        )
        layout.addWidget(self.annotations_search_edit)
        self.annotations_list = QListWidget()
        self.annotations_list.setObjectName("annotationsList")
        self.annotations_list.setMinimumWidth(240)
        self.annotations_list.itemClicked.connect(self._on_annotation_item_clicked)
        layout.addWidget(self.annotations_list)
        buttons = QHBoxLayout()
        self.edit_annotation_button = QPushButton("Изменить")
        self.edit_annotation_button.setObjectName("editAnnotationButton")
        self.edit_annotation_button.clicked.connect(self._edit_selected_annotation)
        buttons.addWidget(self.edit_annotation_button)
        self.delete_annotation_button = QPushButton("Удалить")
        self.delete_annotation_button.setObjectName("deleteAnnotationButton")
        self.delete_annotation_button.clicked.connect(self._delete_selected_annotation)
        buttons.addWidget(self.delete_annotation_button)
        self.export_annotations_button = QPushButton("Экспорт…")
        self.export_annotations_button.setObjectName("exportAnnotationsButton")
        self.export_annotations_button.clicked.connect(
            self._export_annotations_clicked
        )
        buttons.addWidget(self.export_annotations_button)
        layout.addLayout(buttons)
        undo_row = QHBoxLayout()
        self.undo_annotation_button = QPushButton("Отменить")
        self.undo_annotation_button.setObjectName("undoAnnotationButton")
        self.undo_annotation_button.setToolTip(
            "Отменить последнее действие с заметками (Ctrl+Z)"
        )
        self.undo_annotation_button.clicked.connect(self.undo_last_annotation_action)
        undo_row.addWidget(self.undo_annotation_button)
        self.redo_annotation_button = QPushButton("Повторить")
        self.redo_annotation_button.setObjectName("redoAnnotationButton")
        self.redo_annotation_button.setToolTip(
            "Повторить отменённое действие (Ctrl+Y)"
        )
        self.redo_annotation_button.clicked.connect(self.redo_last_annotation_action)
        undo_row.addWidget(self.redo_annotation_button)
        layout.addLayout(undo_row)
        return pane

    def _sync_undo_buttons(self) -> None:
        """Доступность кнопок отмены — по стекам журнала стора."""
        if not hasattr(self, "undo_annotation_button"):
            return
        self.undo_annotation_button.setEnabled(self._annotations.can_undo)
        self.redo_annotation_button.setEnabled(self._annotations.can_redo)

    def annotations_for_book(self) -> list[Annotation]:
        return self._annotations.list_for_book(
            self._filepath, self._book_id or None
        )

    def _effective_chapter_index(self, annotation: Annotation) -> int:
        """Актуальный индекс главы: по ``chapter_id``, иначе сохранённый.

        Индекс в аннотации мог устареть при переупорядочивании spine
        при реэкспорте EPUB — устойчивый id находит главу заново.
        """
        if annotation.chapter_id:
            index = self._chapter_id_to_index.get(annotation.chapter_id)
            if index is not None:
                return index
        return annotation.chapter_index

    def _refresh_annotations_list(self) -> None:
        if not hasattr(self, "annotations_list"):
            return
        query = ""
        if hasattr(self, "annotations_search_edit"):
            query = self.annotations_search_edit.text().strip().casefold()
        self.annotations_list.clear()
        for annotation in self.annotations_for_book():
            if query and query not in annotation.quote.casefold() and (
                query not in annotation.note.casefold()
            ):
                continue
            chapter = self._effective_chapter_index(annotation)
            title = (
                self._chapters[chapter].title
                if 0 <= chapter < len(self._chapters)
                else f"Глава {chapter + 1}"
            )
            snippet = annotation.quote.replace("\n", " ").strip()[:70]
            label = f"{title}: «{snippet}»"
            if annotation.note.strip():
                label += " — есть заметка"
            item = QListWidgetItem(label)
            item.setIcon(_color_icon(annotation.color))
            item.setData(Qt.ItemDataRole.UserRole, annotation.id)
            item.setToolTip(annotation.note or annotation.quote)
            self.annotations_list.addItem(item)
        self._sync_undo_buttons()

    def _header_len(self, chapter_index: int) -> int:
        """Длина служебного заголовка «{title}\\n\\n» перед телом главы в документе."""
        return len(self._chapters[chapter_index].title) + 2

    def _content_offset_at(self, doc_position: int) -> tuple[int, int]:
        """(глава, смещение в её теле) по позиции курсора в документе."""
        if self._is_continuous() and self._segment_offsets:
            chapter_index = 0
            for index, offset in enumerate(self._segment_offsets):
                if offset <= doc_position:
                    chapter_index = index
            base = self._segment_offsets[chapter_index]
            return chapter_index, doc_position - base - self._header_len(chapter_index)
        return self._current_index, doc_position - self._header_len(self._current_index)

    def _doc_position(self, chapter_index: int, content_offset: int) -> int:
        base = self._header_len(chapter_index)
        if self._is_continuous() and chapter_index < len(self._segment_offsets):
            base += self._segment_offsets[chapter_index]
        return base + content_offset

    def create_annotation_from_selection(
        self, color: str = "yellow", note: str = ""
    ) -> Annotation | None:
        """Создать выделение из текущего выделения текста (API для меню/тестов)."""
        if not self._filepath:
            return None
        cursor = self.text_area.textCursor()
        if not cursor.hasSelection():
            return None
        chapter_index, content_offset = self._content_offset_at(
            cursor.selectionStart()
        )
        if not (0 <= chapter_index < len(self._chapters)):
            return None
        content = self._chapters[chapter_index].content
        quote = cursor.selectedText().replace("\u2029", "\n")
        cleaned = quote.strip()
        if len(cleaned) > MAX_QUOTE_LENGTH:
            QMessageBox.warning(
                self,
                "Слишком длинное выделение",
                f"Выделение длиннее {MAX_QUOTE_LENGTH} знаков — "
                "сократите фрагмент и выделите нужное ещё раз.",
            )
            return None
        duplicate = self._annotations.find_duplicate(
            self._filepath,
            chapter_index,
            cleaned,
            self._book_id or None,
        )
        if duplicate is not None:
            if note and not duplicate.note.strip():
                self.update_annotation(duplicate.id, note=note)
            # update_annotation правит копию — вернуть актуальный объект стора.
            return self._annotations.get(duplicate.id) or duplicate
        anchor = create_anchor(content, quote, near=max(0, content_offset))
        if anchor is None:
            return None
        start, end, prefix, suffix = anchor
        annotation = Annotation(
            book_path=self._filepath,
            book_id=self._book_id,
            chapter_index=chapter_index,
            chapter_id=self._chapter_ids[chapter_index],
            quote=content[start:end],
            prefix=prefix,
            suffix=suffix,
            note=note,
            color=color if color in HIGHLIGHT_COLORS else "yellow",
        )
        self._annotations.add(annotation)
        self._warn_if_annotations_not_saved()
        self._refresh_annotations_list()
        self._apply_annotation_formatting()
        return annotation

    def _warn_if_annotations_not_saved(self) -> None:
        """Стор записал ошибку сохранения логом — покажем её и человеку."""
        error = self._annotations.last_save_error
        if error:
            self._annotations.last_save_error = None
            QMessageBox.warning(
                self,
                "Заметки не сохранены",
                f"Не удалось записать файл заметок:\n{error}\n"
                "Заметка останется только в этой сессии.",
            )

    def update_annotation(
        self, annotation_id: str, note: str | None = None, color: str | None = None
    ) -> bool:
        annotation = self._annotations.get(annotation_id)
        if annotation is None:
            return False
        # Перекраска: сначала явная очистка старого фона в том же
        # диапазоне, иначе при перекрытиях может остаться «призрак».
        if (
            color is not None
            and color in HIGHLIGHT_COLORS
            and color != annotation.color
        ):
            self._set_annotation_background(annotation, None)
        # Правим копию: стору нужен нетронутый прежний объект для
        # снимка в журнал отмен (undo вернёт именно его).
        edited = Annotation.from_dict(annotation.to_dict())
        edited.touch(note=note, color=color)
        updated = self._annotations.update(edited)
        self._warn_if_annotations_not_saved()
        self._refresh_annotations_list()
        self._apply_annotation_formatting()
        return updated

    def remove_annotation(self, annotation_id: str) -> bool:
        if not self._annotations.remove(annotation_id):
            return False
        self._warn_if_annotations_not_saved()
        self._refresh_annotations_list()
        self._reload_preserving_position()
        return True

    def _delete_annotation_with_confirmation(self, annotation: Annotation) -> bool:
        """Удаление из UI — с подтверждением; отменить можно кнопкой или Ctrl+Z."""
        snippet = annotation.quote.replace("\n", " ").strip()[:70]
        answer = QMessageBox.question(
            self,
            "Удалить выделение?",
            f"Удалить выделение «{snippet}»?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        return self.remove_annotation(annotation.id)

    def undo_last_annotation_action(self) -> bool:
        """Отменить последнее действие с заметками (журнал стора, многоуровневое)."""
        affected = self._annotations.undo()
        if affected is None:
            return False
        self._warn_if_annotations_not_saved()
        self._anchor_cache.pop(affected.id, None)
        self._refresh_annotations_list()
        self._reload_preserving_position()
        return True

    def redo_last_annotation_action(self) -> bool:
        """Повторить отменённое действие с заметками."""
        affected = self._annotations.redo()
        if affected is None:
            return False
        self._warn_if_annotations_not_saved()
        self._anchor_cache.pop(affected.id, None)
        self._refresh_annotations_list()
        self._reload_preserving_position()
        return True

    def export_annotations_markdown(self) -> str:
        book_title = (
            Path(self._filepath).name if self._filepath else "Книга"
        )
        # Группировка экспорта — по актуальным индексам глав (chapter_id).
        remapped = [
            dataclass_replace(
                a, chapter_index=self._effective_chapter_index(a)
            )
            for a in self.annotations_for_book()
        ]
        return export_markdown(
            remapped,
            [c.title for c in self._chapters],
            book_title,
        )

    def export_annotations_to_file(self, path: str | Path) -> bool:
        """Записать Markdown-экспорт; ошибка — предупреждение, не падение."""
        try:
            Path(path).write_text(
                self.export_annotations_markdown(), encoding="utf-8"
            )
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Экспорт не выполнен",
                f"Не удалось записать файл:\n{exc}",
            )
            return False
        return True

    def _reload_preserving_position(self) -> None:
        index = self._current_index
        fraction = self._current_fraction()
        if self._is_continuous():
            self._continuous_built = False  # сбросить mergeCharFormat-форматы
        self.load_chapter(index, fraction)

    def _resolve_annotation(
        self, annotation: Annotation
    ) -> tuple[int, int] | None:
        """Позиция цитаты в теле главы, с кэшем по отпечатку аннотации.

        Текст книги в жизни окна не меняется; отпечаток (глава+цитата+
        контекст) в ключе сам инвалидирует запись после правки аннотации.
        """
        effective_index = self._effective_chapter_index(annotation)
        fingerprint = (
            effective_index,
            annotation.chapter_id,
            annotation.quote,
            annotation.prefix,
            annotation.suffix,
        )
        cached = self._anchor_cache.get(annotation.id)
        if cached is not None and cached[0] == fingerprint:
            return cached[1]
        resolved: tuple[int, int] | None = None
        if 0 <= effective_index < len(self._chapters):
            resolved = resolve_anchor(
                self._chapters[effective_index].content, annotation
            )
        self._anchor_cache[annotation.id] = (fingerprint, resolved)
        return resolved

    def _set_annotation_background(
        self, annotation: Annotation, qcolor: QColor | None
    ) -> None:
        """Поставить/снять фон диапазона аннотации в текущем документе.

        ``qcolor=None`` — явная очистка (перекраска без «призраков»).
        Диапазоны глав вне текущего документа пропускаются молча.
        """
        if not self._filepath or not hasattr(self, "text_area"):
            return
        chapter_index = self._effective_chapter_index(annotation)
        if not (0 <= chapter_index < len(self._chapters)):
            return
        if not self._is_continuous() and chapter_index != self._current_index:
            return
        if (
            self._is_continuous()
            and self._continuous_built
            and chapter_index not in self._loaded_chapters
        ):
            return  # в ленте ещё заглушка главы — красить нечего
        resolved = self._resolve_annotation(annotation)
        if resolved is None:
            return
        start, end = resolved
        fmt = QTextCharFormat()
        if qcolor is None:
            fmt.setBackground(QBrush(Qt.BrushStyle.NoBrush))
        else:
            fmt.setBackground(qcolor)
        cursor = QTextCursor(self.text_area.document())
        cursor.setPosition(self._doc_position(chapter_index, start))
        cursor.setPosition(
            self._doc_position(chapter_index, end),
            QTextCursor.KeepAnchor,
        )
        cursor.mergeCharFormat(fmt)

    def _apply_annotation_formatting(self) -> None:
        """Раскрасить диапазоны выделений в текущем документе."""
        for annotation in self.annotations_for_book():
            self._set_annotation_background(
                annotation,
                ANNOTATION_QCOLORS.get(
                    annotation.color, ANNOTATION_QCOLORS["yellow"]
                ),
            )

    def _annotation_at_point(self, pos) -> Annotation | None:
        cursor = self.text_area.cursorForPosition(pos)
        if cursor.isNull():
            return None
        chapter_index, offset = self._content_offset_at(cursor.position())
        for annotation in self.annotations_for_book():
            if self._effective_chapter_index(annotation) != chapter_index:
                continue
            resolved = self._resolve_annotation(annotation)
            if resolved and resolved[0] <= offset < resolved[1]:
                return annotation
        return None

    def _on_annotation_item_clicked(self, item: QListWidgetItem) -> None:
        annotation = self._annotations.get(str(item.data(Qt.ItemDataRole.UserRole)))
        if annotation is not None:
            self.jump_to_annotation(annotation.id)

    def jump_to_annotation(self, annotation_id: str) -> bool:
        """Перейти к цитате: глава + выделение диапазона в документе."""
        annotation = self._annotations.get(annotation_id)
        if annotation is None:
            return False
        chapter_index = self._effective_chapter_index(annotation)
        if not (0 <= chapter_index < len(self._chapters)):
            return False
        chapter = self._chapters[chapter_index]
        resolved = self._resolve_annotation(annotation)
        if resolved is None:
            return False
        start, end = resolved
        in_continuous_doc = self._is_continuous() and self._continuous_built
        if not in_continuous_doc and (
            chapter_index != self._current_index or self._is_continuous()
        ):
            fraction = start / max(1, len(chapter.content))
            self.load_chapter(
                chapter_index, fraction if self._is_continuous() else 0.0
            )
        if self._is_continuous() and self._continuous_built:
            # Лента уже построена: глава заметки обязана быть с текстом,
            # иначе курсор встанет в заглушку.
            self._materialize_chapter(chapter_index)
        cursor = QTextCursor(self.text_area.document())
        cursor.setPosition(self._doc_position(chapter_index, start))
        cursor.setPosition(
            self._doc_position(chapter_index, end),
            QTextCursor.KeepAnchor,
        )
        self.text_area.setTextCursor(cursor)
        self.text_area.ensureCursorVisible()
        if in_continuous_doc and self._current_index != chapter_index:
            # Скролл мог не обновить «текущую» главу (цитата у края экрана) —
            # переход по заметке означает именно её главу.
            self._current_index = chapter_index
            self._loading = True
            row = self._toc_row(chapter_index)
            if self.chapter_list.currentRow() != row:
                self.chapter_list.setCurrentRow(row)
            self._loading = False
            self._sync_chapter_header(chapter_index)
        return True

    def _selected_annotation_from_list(self) -> Annotation | None:
        item = self.annotations_list.currentItem()
        if item is None:
            return None
        return self._annotations.get(str(item.data(Qt.ItemDataRole.UserRole)))

    def _prompt_annotation(
        self, *, quote: str, note: str, color: str, allow_jump: bool
    ) -> tuple[str, str, bool] | None:
        """Диалог заметки (#56); None — отмена. Возвращает (текст, цвет, прыжок)."""
        dialog = _AnnotationDialog(
            quote=quote, note=note, color=color, allow_jump=allow_jump, parent=self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.note_text(), dialog.color_key(), dialog.jump_requested

    def _edit_annotation(self, annotation: Annotation) -> None:
        result = self._prompt_annotation(
            quote=annotation.quote,
            note=annotation.note,
            color=annotation.color,
            allow_jump=True,
        )
        if result is None:
            return
        note, color, jump = result
        self.update_annotation(annotation.id, note=note, color=color)
        if jump:
            self.jump_to_annotation(annotation.id)

    def _edit_selected_annotation(self) -> None:
        annotation = self._selected_annotation_from_list()
        if annotation is not None:
            self._edit_annotation(annotation)

    def _delete_selected_annotation(self) -> None:
        annotation = self._selected_annotation_from_list()
        if annotation is not None:
            self._delete_annotation_with_confirmation(annotation)

    def _export_annotations_clicked(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Экспорт заметок", "", "Markdown (*.md)"
        )
        if path:
            self.export_annotations_to_file(path)

    def _add_color_actions(self, menu: QMenu, on_pick) -> None:
        """Пункты цветов: русская подпись + живой цветной квадратик."""
        for color_key in HIGHLIGHT_COLORS:
            action = QAction(
                _color_icon(color_key),
                HIGHLIGHT_COLOR_LABELS.get(color_key, color_key),
                menu,
            )
            action.triggered.connect(
                lambda _checked=False, key=color_key: on_pick(key)
            )
            menu.addAction(action)

    def _on_text_context_menu(self, pos) -> None:
        menu = QMenu(self)
        cursor = self.text_area.textCursor()
        has_selection = cursor.hasSelection()
        annotation_at = self._annotation_at_point(pos)
        if has_selection:
            copy_action = QAction("Копировать", menu)
            copy_action.triggered.connect(
                lambda _checked=False: self._copy_selection_to_clipboard()
            )
            menu.addAction(copy_action)
            create_action = QAction("Выделить", menu)
            create_action.triggered.connect(
                lambda: self.create_annotation_from_selection()
            )
            menu.addAction(create_action)
            note_action = QAction("Выделить с заметкой…", menu)
            note_action.triggered.connect(self._create_note_from_selection)
            menu.addAction(note_action)
            color_menu = menu.addMenu("Цвет выделения")
            self._add_color_actions(
                color_menu,
                lambda key: self.create_annotation_from_selection(color=key),
            )
        if annotation_at is not None:
            if has_selection:
                menu.addSeparator()
            edit_action = QAction("Изменить заметку…", menu)
            edit_action.triggered.connect(
                lambda _checked=False, ann=annotation_at: self._edit_annotation(ann)
            )
            menu.addAction(edit_action)
            recolor_menu = menu.addMenu("Перекрасить")
            self._add_color_actions(
                recolor_menu,
                lambda key, ann=annotation_at: self.update_annotation(
                    ann.id, color=key
                ),
            )
            delete_action = QAction("Удалить выделение", menu)
            delete_action.triggered.connect(
                lambda _checked=False, ann=annotation_at: (
                    self._delete_annotation_with_confirmation(ann)
                )
            )
            menu.addAction(delete_action)
        chapter_action = QAction("Копировать главу", menu)
        chapter_action.triggered.connect(
            lambda _checked=False: self._copy_chapter_to_clipboard()
        )
        menu.addAction(chapter_action)
        menu.addSeparator()
        panel_action = QAction("Панель заметок", menu)
        panel_action.setCheckable(True)
        panel_action.setChecked(self.annotations_button.isChecked())
        panel_action.triggered.connect(self.annotations_button.click)
        menu.addAction(panel_action)
        menu.exec(self.text_area.viewport().mapToGlobal(pos))

    def _create_note_from_selection(self) -> None:
        known_ids = {item.id for item in self.annotations_for_book()}
        annotation = self.create_annotation_from_selection()
        if annotation is None:
            return
        result = self._prompt_annotation(
            quote=annotation.quote,
            note=annotation.note,
            color=annotation.color,
            allow_jump=False,
        )
        if result is None:
            # Отмена — как раньше с голым полем ввода: не создаём ничего.
            # Но существовавшее выделение (дубль) при этом не трогаем.
            if annotation.id not in known_ids:
                self.remove_annotation(annotation.id)
            return
        note, color, _jump = result
        self.update_annotation(annotation.id, note=note, color=color)

    # --- Копирование в буфер обмена -------------------------------------------

    def _reader_status(self, message: str) -> None:
        """Статус-подсказка главному окну (если читалка встроена); без — молча."""
        status_bar = getattr(self.window(), "statusBar", None)
        if callable(status_bar):
            status_bar().showMessage(message, 3000)

    def _copy_selection_to_clipboard(self) -> None:
        """Выделенный фрагмент — в буфер (абзацы QTextEdit идут с \\u2029)."""
        cursor = self.text_area.textCursor()
        if not cursor.hasSelection():
            return
        text = cursor.selectedText().replace("\u2029", "\n")
        QGuiApplication.clipboard().setText(text)
        self._reader_status("Выделение скопировано в буфер обмена")

    @staticmethod
    def _chapter_clipboard_text(chapter: Chapter) -> str:
        """Текст главы для буфера: заголовок + тело (если тело уже с заголовка — как есть)."""
        title = chapter.title.strip()
        if title and not chapter.content.casefold().startswith(title.casefold()):
            return f"{title}\n\n{chapter.content}"
        return chapter.content

    def _copy_chapter_to_clipboard(self) -> None:
        """Текущая глава целиком — в буфер обмена (в непрерывном режиме — глава под серединой экрана)."""
        if not self._chapters:
            return
        index = (
            self._current_index
            if 0 <= self._current_index < len(self._chapters)
            else 0
        )
        chapter = self._chapters[index]
        QGuiApplication.clipboard().setText(self._chapter_clipboard_text(chapter))
        self._reader_status(f"Глава «{chapter.title}» скопирована в буфер обмена")

    # --- Редактирование текста книги (.txt/.md) ------------------------------
    # Режим правок: весь текст одним редактируемым документом. Выход без
    # сохранения — с подтверждением; сохранение пишет UTF-8 в исходный файл
    # или в размеченную копию («ветку»), сигнал text_saved перечитывает
    # книгу в главном окне. EPUB/FB2 — только чтение (кнопка скрыта).

    def _can_edit_text(self) -> bool:
        return (
            self._book_format in ("txt", "md")
            and bool(self._filepath)
            and Path(self._filepath).is_file()
        )

    def _config_bool(self, key: str, default: bool) -> bool:
        value = self._config.get(key)
        return default if value is None else bool(value)

    def _current_paste_filters(self) -> PasteFilters:
        return PasteFilters(
            join_hyphen_breaks=self._config_bool("edit_filter_join_hyphens", True),
            collapse_blank_lines=self._config_bool(
                "edit_filter_collapse_blanks", True
            ),
            trim_line_ends=self._config_bool("edit_filter_trim", True),
            normalize_quotes=self._config_bool("edit_filter_quotes", True),
            normalize_dashes=self._config_bool("edit_filter_dashes", True),
        )

    def _persist_paste_filters(self, filters: PasteFilters) -> None:
        self._config.set_many(
            {
                "edit_filter_join_hyphens": filters.join_hyphen_breaks,
                "edit_filter_collapse_blanks": filters.collapse_blank_lines,
                "edit_filter_trim": filters.trim_line_ends,
                "edit_filter_quotes": filters.normalize_quotes,
                "edit_filter_dashes": filters.normalize_dashes,
            }
        )

    def _set_edit_mode(self, enabled: bool) -> None:
        if enabled == self._editing:
            return
        if enabled:
            self._enter_edit_mode()
        else:
            self._exit_edit_mode()

    def _enter_edit_mode(self) -> None:
        if not self._can_edit_text():
            self.edit_button.blockSignals(True)
            self.edit_button.setChecked(False)
            self.edit_button.blockSignals(False)
            return
        if self.autoscroll_button.isChecked():
            self.autoscroll_button.setChecked(False)
        self._edit_return_index = self._current_index
        self._edit_return_fraction = self._current_fraction()
        self._editing = True
        self._loading = True
        self.text_area.setPlainText(self._full_text)
        self.text_area.document().setModified(False)
        self._loading = False
        self.text_area.setReadOnly(False)
        self.toc_toggle_button.setChecked(False)
        self.edit_panel.setVisible(True)
        self.text_area.setFocus()
        self._reader_status(
            "Режим редактирования: правки сами не сохраняются — кнопка «Сохранить…»"
        )

    def _confirm_discard_edits(self) -> bool:
        answer = QMessageBox.question(
            self,
            "Редактирование книги",
            "Закрыть без сохранения? Все правки будут потеряны.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _exit_edit_mode(self) -> bool:
        """Выйти без сохранения; False — пользователь передумал, остаёмся в правках."""
        if self.text_area.document().isModified() and not self._confirm_discard_edits():
            self.edit_button.blockSignals(True)
            self.edit_button.setChecked(True)
            self.edit_button.blockSignals(False)
            return False
        self._leave_edit_mode()
        return True

    def _leave_edit_mode(self) -> None:
        """Технический выход: вернуть чтение, восстановить главу и долю."""
        self._editing = False
        self.text_area.setReadOnly(True)
        self.edit_panel.setVisible(False)
        self.edit_button.blockSignals(True)
        self.edit_button.setChecked(False)
        self.edit_button.blockSignals(False)
        self.load_chapter(self._edit_return_index, self._edit_return_fraction)

    def _on_back_clicked(self) -> None:
        if (
            self._editing
            and self.text_area.document().isModified()
            and not self._confirm_discard_edits()
        ):
            return
        self.back_requested.emit()

    def _insert_text_at_cursor(self, text: str) -> None:
        cursor = self.text_area.textCursor()
        cursor.insertText(text)
        self.text_area.setTextCursor(cursor)

    def _paste_from_clipboard_with_filters(self, filters: PasteFilters) -> bool:
        raw = QGuiApplication.clipboard().text()
        if not raw.strip():
            self._reader_status("Буфер обмена пуст — нечего вставлять")
            return False
        self._insert_text_at_cursor(apply_paste_filters(raw, filters))
        return True

    def _paste_from_clipboard_dialog(self) -> None:
        dialog = _PasteCleanupDialog(self._current_paste_filters(), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            filters = dialog.selected_filters()
            self._persist_paste_filters(filters)
            self._paste_from_clipboard_with_filters(filters)

    def _add_chapter_at_cursor(self, title: str, body: str) -> None:
        cursor = self.text_area.textCursor()
        new_text, after = insert_chapter_block(
            self.text_area.toPlainText(),
            cursor.position(),
            title.strip() or "Глава",
            body,
        )
        self.text_area.setPlainText(new_text)
        new_cursor = self.text_area.textCursor()
        new_cursor.setPosition(after)
        self.text_area.setTextCursor(new_cursor)
        self.text_area.document().setModified(True)
        self.text_area.setFocus()

    def _add_chapter_dialog(self) -> None:
        clipboard_text = QGuiApplication.clipboard().text()
        dialog = _AddChapterDialog(
            f"Глава {len(self._chapters) + 1}",
            bool(clipboard_text.strip()),
            self._current_paste_filters(),
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        filters = dialog.selected_filters()
        self._persist_paste_filters(filters)
        body = (
            apply_paste_filters(clipboard_text, filters)
            if dialog.paste_enabled()
            else ""
        )
        self._add_chapter_at_cursor(dialog.chapter_title(), body)

    def _save_edit_mode(self, mode: str, label: str) -> Path:
        """Записать правки (overwrite — в файл, иначе — в размеченную копию-«ветку»)."""
        source = Path(self._filepath or "")
        target = source if mode == "overwrite" else unique_copy_path(source, label)
        write_book_text(target, self.text_area.toPlainText())
        self.text_area.document().setModified(False)
        self._leave_edit_mode()
        self.text_saved.emit(str(target))
        return target

    def _save_dialog(self) -> None:
        dialog = _SaveBookDialog(Path(self._filepath or ""), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self._save_edit_mode(dialog.selected_mode(), dialog.label_text())
        except OSError as exc:
            QMessageBox.critical(
                self, "Сохранение книги", f"Не удалось сохранить книгу:\n{exc}"
            )

    # --- Прогресс и оставшееся время -------------------------------------------

    def _is_continuous(self) -> bool:
        return self._reading_mode == "continuous"

    @property
    def reading_mode(self) -> str:
        return self._reading_mode

    def _current_fraction(self) -> float:
        """Доля прочитанного внутри текущей главы (для закладок и прогресса)."""
        if self._is_continuous() and self._continuous_built:
            return self._continuous_fraction()
        return self.scroll_ratio()

    def overall_progress(self) -> float:
        """Доля прочитанного во всей книге (0..1), по словам глав."""
        if self._total_words <= 0:
            return 0.0
        before = (
            self._chapter_word_offsets[self._current_index]
            if 0 <= self._current_index < len(self._chapter_word_offsets)
            else 0
        )
        current = self._chapter_words[self._current_index] if self._chapters else 0
        return (before + current * self._current_fraction()) / self._total_words

    def remaining_reading_minutes(self) -> int:
        remaining_words = max(
            0, self._total_words - round(self.overall_progress() * self._total_words)
        )
        return -(-remaining_words // 200)  # ceil, 200 слов/мин как в статистике

    def _update_progress(self) -> None:
        if not hasattr(self, "progress_bar"):
            return
        self.progress_bar.set_progress(
            self._progress_weights, self._current_index, self._current_fraction()
        )
        minutes = self.remaining_reading_minutes()
        self.remaining_time_label.setText(
            f"Осталось ≈ {format_reading_time(minutes)}" if minutes else "Финишная прямая"
        )

    def _on_progress_clicked(self, index: int) -> None:
        self.load_chapter(index)

    def _sync_chapter_header(self, index: int) -> None:
        self.chapter_info_label.setText(
            f"Глава {index + 1} из {len(self._chapters)}"
        )
        self.prev_button.setEnabled(index > 0)
        self.next_button.setEnabled(index < len(self._chapters) - 1)

    def _on_scroll_changed(self, *_args: object) -> None:
        if self._loading:
            return
        if getattr(self, "_editing", False):
            self._note_reading_activity()
            return  # документ правок — не лента: без материализаций и прогресса
        if self._is_continuous() and self._continuous_built:
            # Ленивая лента: видимая область и её окрестность — с текстом.
            self._materialize_around_viewport()
            index = self._chapter_at_middle()
            if index != self._current_index:
                self._current_index = index
                self._loading = True
                row = self._toc_row(index)
                if self.chapter_list.currentRow() != row:
                    self.chapter_list.setCurrentRow(row)
                self._loading = False
                self._sync_chapter_header(index)
        self._update_progress()
        self._note_reading_activity()  # прокрутка = активность (pause-aware)

    # --- Непрерывный режим -------------------------------------------------------

    def _on_continuous_toggled(self, checked: bool) -> None:
        self._set_reading_mode("continuous" if checked else "chapters")

    def _set_reading_mode(self, mode: str) -> None:
        if getattr(self, "_editing", False):
            return  # смену режима во время правок игнорируем
        if mode == self._reading_mode and (
            mode == "chapters" or self._continuous_built
        ):
            return
        index = self._current_index
        fraction = self._current_fraction()
        self._reading_mode = mode
        self._config.set("reading_mode", mode)
        self.continuous_mode_button.blockSignals(True)
        self.continuous_mode_button.setChecked(mode == "continuous")
        self.continuous_mode_button.blockSignals(False)
        if mode == "continuous":
            self._build_continuous_document()
        else:
            self._continuous_built = False
        self.load_chapter(index, fraction)

    def _clear_document_char_formats(self) -> None:
        """Снять все char-форматы документа сразу после ``setPlainText``.

        ``QTextDocument.setPlainText`` переносит текущий char-формат
        курсора на весь новый текст: после создания цветного выделения
        вся следующая глава (и непрерывная лента) оказывалась залита
        его фоном. Форматы аннотаций накладываются уже после очистки
        (``_apply_annotation_formatting``), поэтому снимать нечего бояться.
        """
        cursor = QTextCursor(self.text_area.document())
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.setCharFormat(QTextCharFormat())

    def _build_continuous_document(self) -> None:
        """Лента из заголовков и заглушек тел; текст глав — по мере чтения.

        Раньше документ собирался целиком из всех глав: на книге в
        десятки мегабайт это секунды сборки и вся её память под текстом,
        хотя читателю нужен только видимый кусок. Теперь каждая глава —
        заголовок + одноблочная заглушка; настоящий текст вставляется
        при подгрузке (``_materialize_chapter``), а офсеты сегментов и
        номера блоков-заголовков сдвигаются инкрементными дельтами.
        """
        self._loaded_chapters = set()
        parts = [
            f"{c.title}\n\n{_CONTINUOUS_PLACEHOLDER}" for c in self._chapters
        ]
        self._segment_offsets = []
        offset = 0
        for part in parts:
            self._segment_offsets.append(offset)
            offset += len(part) + 3  # разделитель "\n\n\n" между сегментами
        self.text_area.setPlainText("\n\n\n".join(parts))
        self._clear_document_char_formats()
        self._apply_typography()
        self._continuous_built = True
        self._heading_blocks = self._find_heading_blocks()
        # Начальная порция: окрестность текущей главы (плавный старт скролла)
        # и главы с аннотациями этой книги — их форматы лягут сразу.
        wanted = {
            index
            for index in (
                self._current_index - 1,
                self._current_index,
                self._current_index + 1,
            )
            if 0 <= index < len(self._chapters)
        }
        for annotation in self.annotations_for_book():
            chapter = self._effective_chapter_index(annotation)
            if 0 <= chapter < len(self._chapters):
                wanted.add(chapter)
        for index in sorted(wanted):
            self._materialize_chapter(index)

    def _find_heading_blocks(self) -> list[int]:
        """Номера блоков-заголовков глав в непрерывном документе (по порядку).

        Один проход по блокам со сверкой позиций с офсетами сегментов:
        строка тела главы, совпадающая с заголовком следующей главы,
        границу сегмента не уводит (в отличие от поиска по тексту).
        """
        wanted = set(self._segment_offsets)
        found: list[int] = []
        block = self.text_area.document().begin()
        while block.isValid():
            if block.position() in wanted:
                found.append(block.blockNumber())
            block = block.next()
        return found

    def _materialize_chapter(self, index: int) -> bool:
        """Вставить настоящий текст главы в ленту вместо заглушки.

        Офсеты сегментов и номера блоков-заголовков ниже главы
        сдвигаются ровно на прирост символов/блоков. Возвращает
        ``True``, если глава действительно была подгружена.
        """
        if (
            not self._continuous_built
            or index in self._loaded_chapters
            or not (0 <= index < len(self._chapters))
        ):
            return False
        document = self.text_area.document()
        header = document.findBlock(self._segment_offsets[index])
        if not header.isValid():
            return False
        # Структура сегмента: заголовок, пустая строка, тело (у заглушки — один блок).
        placeholder = header.next()
        if placeholder.isValid():
            placeholder = placeholder.next()
        if not placeholder.isValid():
            return False
        content = self._chapters[index].content
        cursor = QTextCursor(placeholder)
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        cursor.movePosition(
            QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
        )
        cursor.insertText(content)
        delta_chars = len(content) - len(_CONTINUOUS_PLACEHOLDER)
        delta_blocks = content.count("\n")
        for later in range(index + 1, len(self._segment_offsets)):
            self._segment_offsets[later] += delta_chars
        for later in range(index + 1, len(self._heading_blocks)):
            self._heading_blocks[later] += delta_blocks
        self._loaded_chapters.add(index)
        # Межстрочный интервал новым блокам не выставляем: вставка
        # наследует формат блока заглушки (ему интервал задан при сборке
        # ленты и при каждой смене типографики), а диапазонный
        # setBlockFormat стоил столько же времени, сколько сам insertText.
        # Аннотации этой главы (созданные, напр., в режиме по главам до
        # подгрузки) красим поверх свежего текста.
        for annotation in self.annotations_for_book():
            if self._effective_chapter_index(annotation) == index:
                self._set_annotation_background(
                    annotation,
                    ANNOTATION_QCOLORS.get(
                        annotation.color, ANNOTATION_QCOLORS["yellow"]
                    ),
                )
        return True

    def _materialize_next_unloaded(self, direction: int) -> bool:
        """Догрузить ближайшую незагруженную главу в сторону ``direction`` (#26).

        Бесшовность ленты у краёв: колесо/страница на границе бара получают
        настоящую главу из заглушки и могут двигаться дальше. Рост над
        видимой областью компенсируется возвратом верхнего блока наверх.
        """
        if not self._continuous_built or not self._chapters:
            return False
        base = self._chapter_at_middle()
        target = None
        indexes = (
            range(base + 1, len(self._chapters))
            if direction > 0
            else range(base - 1, -1, -1)
        )
        for index in indexes:
            if index not in self._loaded_chapters:
                target = index
                break
        if target is None:
            return False
        top_chapter = self._chapter_at_top()
        top_block = self._top_block_number()
        self._loading = True
        try:
            materialized = self._materialize_chapter(target)
        finally:
            self._loading = False
        if materialized and target < top_chapter:
            shifted = self._chapters[target].content.count("\n")
            if shifted:
                self._scroll_block_to_top(top_block + shifted)
        return materialized

    def _materialize_around_viewport(self) -> None:
        """Подгрузить главы видимой области и по одной соседней с каждой стороны."""
        if not self._continuous_built or not self._chapters:
            return
        top_chapter = self._chapter_at_top()
        middle_chapter = self._chapter_at_middle()
        low = max(0, min(top_chapter, middle_chapter) - 1)
        high = min(len(self._chapters) - 1, max(top_chapter, middle_chapter) + 1)
        wanted = [
            index
            for index in range(low, high + 1)
            if index not in self._loaded_chapters
        ]
        if not wanted:
            return
        top_block = self._top_block_number()
        shifted_blocks = 0
        self._loading = True
        try:
            for index in wanted:
                if self._materialize_chapter(index) and index < top_chapter:
                    shifted_blocks += self._chapters[index].content.count("\n")
            if shifted_blocks:
                # Рост над видимой областью сдвинул её: вернуть прежний
                # верхний блок наверх экрана.
                self._scroll_block_to_top(top_block + shifted_blocks)
        finally:
            self._loading = False

    def _scroll_block_to_top(self, block_number: int) -> None:
        """Поставить блок наверху видимой области (доля блоков → скроллбар)."""
        _family, _size, spacing = self._read_typography()
        line_height = max(
            1.0, QFontMetrics(self.text_area.font()).height() * spacing / 100.0
        )
        visible_blocks = max(1, int(self.text_area.viewport().height() / line_height))
        total_blocks = self.text_area.document().blockCount()
        max_first = max(0, total_blocks - visible_blocks)
        first_block = min(block_number, max_first)
        bar = self.text_area.verticalScrollBar()
        if bar.maximum() > 0 and max_first > 0:
            bar.setValue(round(first_block / max_first * bar.maximum()))

    def _top_block_number(self) -> int:
        cursor = self.text_area.cursorForPosition(QPoint(0, 0))
        return cursor.block().blockNumber() if not cursor.isNull() else 0

    def _chapter_span(self, index: int) -> tuple[int, int]:
        headings = self._heading_blocks
        if index >= len(headings):
            return (0, self.text_area.document().blockCount())
        start = headings[index]
        end = (
            headings[index + 1]
            if index + 1 < len(headings)
            else self.text_area.document().blockCount()
        )
        return (start, max(start + 1, end))

    def _chapter_at_block(self, block_number: int) -> int:
        # Бинарный поиск по заголовкам (perf #9): линейный проход по всем
        # главам на каждый тик прокрутки (2299 "глав" на большой книге).
        index = bisect_right(self._heading_blocks, block_number) - 1
        return max(0, index)

    def _chapter_at_top(self) -> int:
        return self._chapter_at_block(self._top_block_number())

    def _chapter_at_middle(self) -> int:
        """Глава в середине экрана — устойчивее верха для коротких книг."""
        y = max(0, self.text_area.viewport().height() // 2)
        cursor = self.text_area.cursorForPosition(QPoint(0, y))
        if cursor.isNull():
            return self._current_index
        return self._chapter_at_block(cursor.block().blockNumber())

    def _continuous_fraction(self) -> float:
        start, end = self._chapter_span(self._current_index)
        span = max(1, end - start)
        fraction = (self._top_block_number() - start) / span
        return max(0.0, min(1.0, fraction))

    def _scroll_to_chapter_continuous(self, index: int, fraction: float) -> None:
        if not self._heading_blocks:
            self._heading_blocks = self._find_heading_blocks()
        if not self._heading_blocks:
            return
        start, end = self._chapter_span(index)
        target = start + round(max(0.0, min(1.0, fraction)) * max(0, end - start - 1))
        block = self.text_area.document().findBlockByNumber(target)
        cursor = QTextCursor(block)
        self.text_area.setTextCursor(cursor)
        # ensureCursorVisible оставил бы заголовок у нижнего края; считаем
        # скролл по доле блоков вручную, чтобы целевой блок был наверху.
        self._scroll_block_to_top(target)
        self.text_area.ensureCursorVisible()

    def _build_edit_panel(self) -> QWidget:
        """Панель режима редактирования (видна только в режиме правок)."""
        panel = QWidget()
        panel.setObjectName("readerEditPanel")
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("Редактирование:"))
        self.edit_paste_button = QPushButton("Вставить из буфера с очисткой…")
        self.edit_paste_button.setObjectName("editPasteButton")
        self.edit_paste_button.clicked.connect(self._paste_from_clipboard_dialog)
        layout.addWidget(self.edit_paste_button)
        self.edit_add_chapter_button = QPushButton("Добавить главу…")
        self.edit_add_chapter_button.setObjectName("editAddChapterButton")
        self.edit_add_chapter_button.clicked.connect(self._add_chapter_dialog)
        layout.addWidget(self.edit_add_chapter_button)
        self.edit_save_button = QPushButton("Сохранить…")
        self.edit_save_button.setObjectName("editSaveButton")
        self.edit_save_button.clicked.connect(self._save_dialog)
        layout.addWidget(self.edit_save_button)
        self.edit_cancel_button = QPushButton("Выйти без сохранения")
        self.edit_cancel_button.setObjectName("editCancelButton")
        self.edit_cancel_button.clicked.connect(lambda: self._set_edit_mode(False))
        layout.addWidget(self.edit_cancel_button)
        layout.addStretch()
        panel.setVisible(False)
        return panel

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
        book_type = (
            self._config.get_book_typography(self._filepath) or {}
        )
        current_font = str(
            book_type.get("font_family")
            or self._config.get("font_family")
            or "Literata"
        )
        font_index = self.typography_font_combo.findText(current_font)
        if font_index < 0:
            self.typography_font_combo.insertItem(0, current_font)
            font_index = 0
        set_combo_font_previews(self.typography_font_combo)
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

        layout.addWidget(QLabel("Автоскорость:"))
        self.autoscroll_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.autoscroll_speed_slider.setObjectName("autoscrollSpeedSlider")
        self.autoscroll_speed_slider.setRange(20, 600)
        self.autoscroll_speed_slider.setValue(self._autoscroll_speed)
        layout.addWidget(self.autoscroll_speed_slider)
        self.autoscroll_speed_label = QLabel(f"{self._autoscroll_speed} px/s")
        self.autoscroll_speed_label.setObjectName("autoscrollSpeedLabel")
        layout.addWidget(self.autoscroll_speed_label)
        self.click_zones_box = QCheckBox("Клик-зоны")
        self.click_zones_box.setObjectName("clickZonesBox")
        self.click_zones_box.setToolTip("Клик у правого/левого края — страница вперёд/назад")
        self.click_zones_box.setChecked(self._click_zones_enabled)
        layout.addWidget(self.click_zones_box)
        # #26: ширина краевых зон настраивается (процент ширины текста).
        layout.addWidget(QLabel("Ширина клик-зон:"))
        self.click_zone_width_slider = QSlider(Qt.Orientation.Horizontal)
        self.click_zone_width_slider.setObjectName("clickZoneWidthSlider")
        self.click_zone_width_slider.setRange(5, 45)
        self.click_zone_width_slider.setValue(self._click_zone_percent)
        layout.addWidget(self.click_zone_width_slider)
        self.click_zone_width_label = QLabel(f"{self._click_zone_percent}%")
        self.click_zone_width_label.setObjectName("clickZoneWidthLabel")
        layout.addWidget(self.click_zone_width_label)

        size = self._initial_int(book_type, "font_size", 14, 8, 40)
        self.typography_size_slider.setValue(size)
        self.typography_size_spin.setValue(size)
        spacing = self._initial_int(book_type, "line_spacing", 120, 90, 180)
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
        self.autoscroll_speed_slider.valueChanged.connect(self._on_autoscroll_speed_changed)
        self.click_zones_box.toggled.connect(self._on_click_zones_toggled)
        self.click_zone_width_slider.valueChanged.connect(self._on_click_zone_width_changed)
        return panel

    def _config_int(self, key: str, default: int, low: int, high: int) -> int:
        try:
            value = int(self._config.get(key) or default)
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))

    def _initial_int(
        self, book_type: dict, key: str, default: int, low: int, high: int
    ) -> int:
        """Значение типографики на книгу поверх глобального дефолта конфига."""
        if key in book_type:
            try:
                return max(low, min(high, int(book_type[key])))
            except (TypeError, ValueError):
                pass
        return self._config_int(key, default, low, high)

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
        self._update_text_column()
        if save:
            values = {
                "font_family": family,
                "font_size": size,
                "line_spacing": spacing,
            }
            self._config.set_many(values)
            if self._filepath:
                # Типографика запоминается на книгу поверх глобальных дефолтов.
                self._config.set_book_typography(self._filepath, values)

    def _apply_line_spacing(self, percent: int) -> None:
        document = self.text_area.document()
        block_format = QTextBlockFormat()
        # ProportionalHeight в Qt задаётся в процентах: 120 == 120 %.
        block_format.setLineHeight(
            float(percent),
            QTextBlockFormat.LineHeightTypes.ProportionalHeight.value,
        )
        # Один проход по всему документу: цикл по блокам с setBlockFormat
        # на видимом документе даёт квадратичную инвалидацию раскладки
        # (на книге в 5 МБ — ~100 с), selectAll укладывается в ~1 с.
        cursor = QTextCursor(document)
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.setBlockFormat(block_format)

    def _on_typography_changed(self, *_args: object) -> None:
        # Дискретный выбор (шрифт в комбобоксе) — сохраняем сразу и снимаем
        # отложенную запись: значения читаются из тех же виджетов.
        if self._typography_syncing or not hasattr(self, "text_area"):
            return
        self._typography_save_timer.stop()
        self._pending_typography_save = False
        self._apply_typography(save=True)

    def _on_typography_slider_changed(self) -> None:
        """Тик слайдера/спина Aa: живой рендер без записи в конфиг (P0-7).

        Раньше каждый тик писал конфиг дважды (``set_many`` + per-book) и
        применял интервал ко всему документу — на ленте это десятки
        миллисекунд на тик и поток записей на диск при ведении ползунка.
        Теперь на тик — только ``setFont`` (дешёвый, общий для документа),
        а интервал и сохранение уходят в дебаунс 250 мс: один проход по
        документу и одна запись на жест.
        """
        if self._typography_syncing or not hasattr(self, "text_area"):
            return
        family, size, _spacing = self._read_typography()
        self.text_area.setFont(QFont(family, size))
        self._update_text_column()
        self._pending_typography_save = True
        self._typography_save_timer.start()

    def _flush_pending_settings(self) -> None:
        """Сбросить отложенные записи типографики и вспомогательных слайдеров.

        Вызывается таймером дебаунса и при уходе со страницы (hideEvent),
        чтобы последнее выставленное значение не потерялось.
        """
        self._typography_save_timer.stop()
        if self._pending_typography_save:
            self._pending_typography_save = False
            self._apply_typography(save=True)  # интервал + один set_many + per-book
        if self._pending_aux_save:
            self._pending_aux_save = False
            self._config.set_many(
                {
                    "autoscroll_speed": self._autoscroll_speed,
                    "click_zone_percent": self._click_zone_percent,
                }
            )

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
        self._on_typography_slider_changed()

    def _on_size_spin(self, value: int) -> None:
        self._sync_value(self.typography_size_slider, value)
        self._on_typography_slider_changed()

    def _on_line_spacing_slider(self, value: int) -> None:
        self._sync_value(self.typography_line_spacing_spin, value)
        self._on_typography_slider_changed()

    def _on_line_spacing_spin(self, value: int) -> None:
        self._sync_value(self.typography_line_spacing_slider, value)
        self._on_typography_slider_changed()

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
        """Показать главу; индекс вне диапазона откатывается к первой.

        В непрерывном режиме документ строится один раз, переход — скролл
        к заголовку главы (+ доля внутри главы из ``yview_pos``).
        """
        if getattr(self, "_editing", False):
            return  # в режиме правок документ целый — главы не переключаем
        self._note_reading_chapter(index, yview_pos)
        if index < 0 or index >= len(self._chapters):
            index = 0
        fraction = max(0.0, min(1.0, yview_pos))

        self._loading = True
        try:
            self._current_index = index
            row = self._toc_row(index)
            if self.chapter_list.currentRow() != row:
                self.chapter_list.setCurrentRow(row)

            if self._is_continuous():
                if not self._continuous_built:
                    self._build_continuous_document()
                self._materialize_chapter(index)
                self._scroll_to_chapter_continuous(index, fraction)
            else:
                chapter = self._chapters[index]
                self.text_area.setPlainText(f"{chapter.title}\n\n{chapter.content}")
                self._clear_document_char_formats()
                # Шрифт/интервал после текста: setPlainText сбрасывает
                # форматирование блоков, включая межстрочный интервал.
                self._apply_typography()
                bar = self.text_area.verticalScrollBar()
                bar.setValue(round(fraction * max(1, bar.maximum())))

            self._highlight_selections = []
            self.text_area.setExtraSelections([])
            self._apply_annotation_formatting()
            self._sync_chapter_header(index)
        finally:
            self._loading = False
        self._update_progress()
        self._update_text_column()

    def next_chapter(self) -> None:
        if self._current_index < len(self._chapters) - 1:
            self.load_chapter(self._current_index + 1)

    def prev_chapter(self) -> None:
        if self._current_index > 0:
            self.load_chapter(self._current_index - 1)

    def _on_toc_changed(self, row: int) -> None:
        if self._loading or row < 0:
            return
        # Строка группы открывает её первую главу (группы — только при
        # сотнях микроглав; обычно группа = одна глава).
        groups = getattr(self, "_toc_groups", None)
        if groups is not None and row < len(groups):
            self.load_chapter(groups[row][0])
        else:
            self.load_chapter(row)
        # Выдвижное оглавление: выбрали главу — панель уезжает обратно.
        self.toc_toggle_button.setChecked(False)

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
        hits = self.run_global_search()
        if hits:
            self.jump_to_search_hit(hits[0])

    # --- память поиска по книге (#22) ------------------------------------

    _SEARCH_MEMORY_MAX_BOOKS = 50
    SEARCH_PAGE_SIZE = 200

    def _search_memory_key(self) -> str:
        return self._book_id or self._filepath or ""

    def _saved_search_for_book(self) -> dict:
        """Сохранённый запрос этой книги; legacy-глобальный — fallback."""
        key = self._search_memory_key()
        store = self._config.get("reader_search_by_book")
        if key and isinstance(store, dict):
            entry = store.get(key)
            if isinstance(entry, dict) and entry.get("query"):
                return entry
        legacy_query = self._config.get("reader_search_query")
        if isinstance(legacy_query, str) and legacy_query:
            return {
                "query": legacy_query,
                "case": bool(self._config.get("reader_search_case")),
                "whole_word": bool(self._config.get("reader_search_whole_word")),
            }
        return {}

    def _remember_search(self, query: str, case: bool, whole_word: bool) -> None:
        """Запомнить запрос для этой книги (+ legacy-зеркало последнего)."""
        self._config.set("reader_search_query", query)
        self._config.set("reader_search_case", case)
        self._config.set("reader_search_whole_word", whole_word)
        key = self._search_memory_key()
        if not key:
            return
        store = self._config.get("reader_search_by_book")
        store = dict(store) if isinstance(store, dict) else {}
        store.pop(key, None)
        store[key] = {"query": query, "case": case, "whole_word": whole_word}
        while len(store) > self._SEARCH_MEMORY_MAX_BOOKS:
            store.pop(next(iter(store)))
        self._config.set("reader_search_by_book", store)

    def _forget_search_for_book(self) -> None:
        """Забыть сохранённый запрос этой книги (кнопка «Очистить»)."""
        key = self._search_memory_key()
        store = self._config.get("reader_search_by_book")
        if key and isinstance(store, dict) and key in store:
            store = dict(store)
            del store[key]
            self._config.set("reader_search_by_book", store)
        self._config.set("reader_search_query", "")
        self._config.set("reader_search_case", False)
        self._config.set("reader_search_whole_word", False)

    def _clear_search_memory(self) -> None:
        """Сбросить запрос, результаты и память этой книги."""
        self._forget_search_for_book()
        self.search_edit.clear()
        self.search_results_list.clear()
        self._search_hits = []
        self._search_total = 0
        self._search_shown = 0
        self._last_search = None
        self.search_more_button.setVisible(False)
        self.search_summary_label.setText("")
        self.search_results_panel.setVisible(False)

    def run_global_search(
        self,
        query: str | None = None,
        *,
        whole_word: bool | None = None,
        case_sensitive: bool | None = None,
    ) -> list[BookSearchHit]:
        """Глубокий поиск по всей книге: совпадения с контекстом в панель по главам."""
        text_query = self.search_edit.text().strip() if query is None else query.strip()
        self._search_hits = []
        self._search_spans = None
        self.search_results_list.clear()
        if not text_query:
            self.search_summary_label.setText("")
            self.search_results_panel.setVisible(False)
            return []
        effective_case = (
            self.search_case_box.isChecked()
            if case_sensitive is None
            else case_sensitive
        )
        effective_whole = (
            self.search_whole_word_box.isChecked()
            if whole_word is None
            else whole_word
        )
        # Запомнить запрос и опции для этой книги (#22; раньше — глобально).
        self._remember_search(text_query, effective_case, effective_whole)
        self._last_search = (text_query, effective_case, effective_whole)
        # Один проход по книге: страница совпадений + точный итог + спаны
        # (P0-6; раньше — count_in_book, search_in_book и chapter_spans
        # тремя полными проходами, причём спаны пересчитывались на каждой
        # странице догрузки). Спаны из извлечения (#21) — точные; ядро
        # возвращает разрешённые, кэшируем для следующих страниц.
        page = search_book_page(
            self._full_text,
            self._chapters,
            text_query,
            case_sensitive=effective_case,
            whole_word=effective_whole,
            spans=self._extraction_spans,
            limit=self.SEARCH_PAGE_SIZE,
        )
        hits = list(page.hits)
        self._search_total = page.total
        self._search_hits = hits
        self._search_shown = len(hits)
        self._search_spans = (
            list(page.spans)
            if page.spans
            else (
                list(self._extraction_spans)
                if self._extraction_spans is not None
                else chapter_spans(self._full_text, self._chapters)
            )
        )
        self._populate_search_results(hits, text_query, total=self._search_total)
        self.search_more_button.setVisible(self._search_shown < self._search_total)
        self.search_results_panel.setVisible(True)
        return hits

    def _load_next_search_page(self) -> None:
        """Ленивая догрузка следующей страницы совпадений (кнопка «Показать ещё»)."""
        if self._search_shown >= self._search_total or self._last_search is None:
            return
        query, case, whole = self._last_search
        # Спаны — закэшированные с первой страницы (_search_spans), не
        # _extraction_spans: у .txt их нет, и подстрочный пересчёт на каждой
        # странице стоил полного прохода по книге (P0-6).
        page = search_book_page(
            self._full_text,
            self._chapters,
            query,
            case_sensitive=case,
            whole_word=whole,
            spans=self._search_spans,
            limit=self.SEARCH_PAGE_SIZE,
            offset=self._search_shown,
        )
        hits = list(page.hits)
        self._search_total = page.total
        if not hits:
            self.search_more_button.setVisible(False)
            return
        self._search_shown += len(hits)
        self._search_hits.extend(hits)
        self._append_search_groups(hits)
        self.search_more_button.setVisible(self._search_shown < self._search_total)
        self._update_search_summary(query, self._search_total, self._search_shown)

    def apply_search_query(
        self, query: str, *, whole_word: bool = False
    ) -> list[BookSearchHit]:
        """Найти запрос по всей книге и прыгнуть к первому совпадению (из аналитики)."""
        self.search_edit.setText(query)
        hits = self.run_global_search(whole_word=whole_word, case_sensitive=False)
        if hits:
            self.jump_to_search_hit(hits[0])
        return hits

    def _update_search_summary(self, query: str, total: int, shown: int) -> None:
        """Сводка панели поиска: точное всего, при обрезке — и показано (#22)."""
        if total == 0:
            self.search_summary_label.setText(f"«{query}»: ничего не найдено")
            return
        chapter_count = len(
            {hit.chapter_index for hit in self._search_hits}
        )
        text = (
            f"«{query}»: {total} "
            f"{_plural_ru(total, ('совпадение', 'совпадения', 'совпадений'))}"
        )
        if shown < total:
            text += f" · показано {shown}"
        elif chapter_count:
            text += (
                f" в {chapter_count} "
                f"{_plural_ru(chapter_count, ('главе', 'главах', 'главах'))}"
            )
        self.search_summary_label.setText(text)

    def _append_search_groups(self, hits: list[BookSearchHit]) -> None:
        """Дописать группу хитов в список результатов (страница целиком)."""
        groups: dict[int | None, list[BookSearchHit]] = {}
        order: list[int | None] = []
        for hit in hits:
            if hit.chapter_index not in groups:
                groups[hit.chapter_index] = []
                order.append(hit.chapter_index)
            groups[hit.chapter_index].append(hit)
        for index in order:
            group = groups[index]
            if index is not None and 0 <= index < len(self._chapters):
                title = self._chapters[index].title or "Без названия"
            else:
                title = "(до первой главы)"
            header = QListWidgetItem(
                f"{title} — {len(group)} "
                f"{_plural_ru(len(group), ('совпадение', 'совпадения', 'совпадений'))}"
            )
            header.setData(Qt.ItemDataRole.UserRole, None)
            header_font = QFont()
            header_font.setBold(True)
            header.setFont(header_font)
            self.search_results_list.addItem(header)
            for hit in group:
                snippet = hit.snippet
                if len(snippet) > 150:
                    snippet = snippet[:150] + "…"
                item = QListWidgetItem(snippet)
                item.setData(Qt.ItemDataRole.UserRole, hit)
                self.search_results_list.addItem(item)

    def _populate_search_results(
        self, hits: list[BookSearchHit], query: str, *, total: int | None = None
    ) -> None:
        self._append_search_groups(hits)
        self._update_search_summary(query, total if total is not None else len(hits), len(hits))

    def _on_search_result_clicked(self, item: QListWidgetItem) -> None:
        hit = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(hit, BookSearchHit):
            self.jump_to_search_hit(hit)

    def _hit_chapter_index(self, hit: BookSearchHit) -> int | None:
        """Глава совпадения; попадание в заголовок/разделитель относится к следующей."""
        if self._search_spans is None or hit.chapter_index is None:
            return None
        index = hit.chapter_index
        if not 0 <= index < len(self._search_spans):
            return None
        rel = hit.offset - self._search_spans[index][0]
        if rel > len(self._chapters[index].content) and index + 1 < len(
            self._search_spans
        ):
            index += 1
        return index

    def _hit_document_position(self, hit: BookSearchHit, index: int) -> int:
        """Позиция совпадения в текущем документе (вызывать после load_chapter)."""
        assert self._search_spans is not None
        rel = hit.offset - self._search_spans[index][0]
        pos = len(self._chapters[index].title) + 2 + rel
        if self._is_continuous():
            offsets = getattr(self, "_segment_offsets", [])
            if index < len(offsets):
                pos += offsets[index]
        return max(0, pos)

    def jump_to_search_hit(self, hit: BookSearchHit) -> bool:
        """Перейти к совпадению: глава, жёлтая подсветка всех в ней, курсор на целевом."""
        index = self._hit_chapter_index(hit)
        if index is None:
            return False
        self.load_chapter(index)
        document = self.text_area.document()
        limit = max(0, document.characterCount() - 1)
        fmt = QTextCharFormat()
        fmt.setBackground(QColor("yellow"))
        fmt.setForeground(QColor("black"))
        selections: list[QTextEdit.ExtraSelection] = []
        target_cursor: QTextCursor | None = None
        for other in self._search_hits:
            if self._hit_chapter_index(other) != index:
                continue
            pos = min(self._hit_document_position(other, index), limit)
            cursor = QTextCursor(document)
            cursor.setPosition(pos)
            cursor.setPosition(
                min(pos + len(other.matched), limit), QTextCursor.MoveMode.KeepAnchor
            )
            selection = QTextEdit.ExtraSelection()
            selection.format = fmt
            selection.cursor = cursor
            selections.append(selection)
            if other is hit:
                target_cursor = QTextCursor(cursor)
        self._highlight_selections = selections
        self.text_area.setExtraSelections(selections)
        if target_cursor is not None:
            self.text_area.setTextCursor(target_cursor)
            self.text_area.ensureCursorVisible()
        return True

    def scroll_ratio(self) -> float:
        bar = self.text_area.verticalScrollBar()
        maximum = bar.maximum()
        if maximum <= 0:
            return 0.0
        return bar.value() / maximum

    def save_bookmark(self) -> bool:
        """Сохранить главу и долю внутри неё (0..1) в конфиг."""
        if getattr(self, "_editing", False):
            return False  # позиция «всей книги одним документом» закладке не нужна
        if not self._filepath:
            return False
        chapter_id = ""
        if 0 <= self._current_index < len(self._chapter_ids):
            chapter_id = self._chapter_ids[self._current_index]
        self._config.save_bookmark(
            self._filepath,
            self._current_index,
            self._current_fraction(),
            chapter_id,
        )
        error = getattr(self._config, "last_save_error", None)
        if error:
            self._reader_status(f"Закладка не сохранена: {error}")
        return True

    def _bookmark_clicked(self) -> None:
        if self.save_bookmark():
            QMessageBox.information(self, "Закладка", "Сохранено")
