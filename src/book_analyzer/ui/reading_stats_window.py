# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Страница статистики чтения: минуты по дням, серии, книги и сессии.

Данные — журнал сессий (``core.reading`` + ``reading_store``), который
читалка пишет по одному разу при уходе со страницы; страница только
считает агрегаты и рисует. График и календарь нарисованы вручную на
QPainter/QLabel без зависимости от QtCharts.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, timedelta

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.core import (
    DayReadingStats,
    ReadingSession,
    book_reading_totals,
    daily_reading_stats,
    format_int,
    parse_iso_datetime,
    reading_overview,
    reading_series,
)

_BAR_COLOR = QColor("#5b7fa6")
_BAR_TODAY_COLOR = QColor("#7fae56")
_GOAL_COLOR = QColor("#c0504d")


def _format_duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} мин"
    hours, rest = divmod(minutes, 60)
    return f"{hours} ч {rest:02d} мин" if rest else f"{hours} ч"


def _plural_days(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "день"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "дня"
    return "дней"


class _MinutesChart(QWidget):
    """Столбцы минут по дням за 30 дней; красная пунктирная линия — цель."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._series: list[DayReadingStats] = []
        self._goal_minutes = 0
        self._today = ""
        self.setMinimumHeight(170)

    def set_data(
        self, series: list[DayReadingStats], *, goal_minutes: int, today: str
    ) -> None:
        self._series = series
        self._goal_minutes = goal_minutes
        self._today = today
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._series:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        margin = 8
        bottom = self.height() - 18
        top = 8
        plot_height = max(1, bottom - top)
        peak = max(30.0, float(self._goal_minutes), *(d.minutes for d in self._series))
        bar_width = max(2, (self.width() - 2 * margin) // len(self._series))
        for index, day in enumerate(self._series):
            height = int(day.minutes / peak * plot_height)
            if height <= 0:
                continue
            color = _BAR_TODAY_COLOR if day.date == self._today else _BAR_COLOR
            x = margin + index * bar_width + 1
            painter.fillRect(x, bottom - height, max(1, bar_width - 2), height, color)
        if self._goal_minutes > 0:
            y = bottom - int(self._goal_minutes / peak * plot_height)
            pen = QPen(_GOAL_COLOR)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(margin, y, self.width() - margin, y)
            painter.setPen(_GOAL_COLOR)
            painter.drawText(margin + 2, max(12, y - 4), f"цель {self._goal_minutes} мин")
        painter.end()


class ReadingStatsWindow(QWidget):
    """Страница «Статистика чтения» (сессии читалки → сводка по дням и книгам)."""

    back_requested = Signal()
    goal_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # Имя корня страницы — для правила фона темы (bg_main): без него
        # страница красилась светлой системной палитрой поверх тёмной темы.
        self.setObjectName("readingStatsPage")
        self._sessions: list[ReadingSession] = []
        self._titles: dict[str, str] = {}
        self._goal_minutes = 20

        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self.back_button = QPushButton("← Книги")
        self.back_button.setObjectName("readingStatsBackButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        header.addWidget(self.back_button)
        title = QLabel("Статистика чтения")
        title.setObjectName("readingStatsTitle")
        header.addWidget(title)
        header.addStretch()
        layout.addLayout(header)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Цель в день:"))
        self.goal_spin = QSpinBox()
        self.goal_spin.setObjectName("readingGoalSpin")
        self.goal_spin.setRange(0, 480)
        self.goal_spin.setSuffix(" мин")
        self.goal_spin.setToolTip("0 — без цели: серией считается любой день с чтением")
        self.goal_spin.valueChanged.connect(self._on_goal_spin_changed)
        controls.addWidget(self.goal_spin)
        controls.addWidget(QLabel("(0 — без цели)"))
        controls.addStretch()
        layout.addLayout(controls)

        self.summary_label = QLabel("")
        self.summary_label.setObjectName("readingSummaryLabel")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.chart = _MinutesChart()
        self.chart.setObjectName("readingChart")
        layout.addWidget(self.chart)

        layout.addWidget(QLabel("Последние 5 недель"))
        self.calendar_widget = QWidget()
        self.calendar_widget.setObjectName("readingCalendar")
        self._calendar_layout = QVBoxLayout(self.calendar_widget)
        self._calendar_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.calendar_widget)

        self.books_table = QTableWidget()
        self.books_table.setObjectName("readingBooksTable")
        self.books_table.setColumnCount(5)
        self.books_table.setHorizontalHeaderLabels(
            ["Книга", "Время", "Слов", "Сессий", "Прогресс"]
        )
        self.books_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.books_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.books_table)

        layout.addWidget(QLabel("Последние сессии"))
        self.recent_list = QListWidget()
        self.recent_list.setObjectName("readingRecentList")
        self.recent_list.setMaximumHeight(160)
        layout.addWidget(self.recent_list)

    # --- Данные ---------------------------------------------------------------

    def refresh(
        self,
        sessions: Iterable[ReadingSession],
        titles: Mapping[str, str] | None = None,
        *,
        goal_minutes: int = 20,
    ) -> None:
        """Пересчитать всё из сессий журнала (вызывает главное окно при открытии)."""
        self._sessions = list(sessions)
        self._titles = dict(titles or {})
        self._goal_minutes = goal_minutes
        self.goal_spin.blockSignals(True)
        self.goal_spin.setValue(goal_minutes)
        self.goal_spin.blockSignals(False)
        self._render()

    def _on_goal_spin_changed(self, value: int) -> None:
        self._goal_minutes = value
        self.goal_changed.emit(value)
        self._render()

    def _render(self) -> None:
        today = date.today()
        sessions = self._sessions
        if not sessions:
            self.summary_label.setText(
                "Журнал пуст: откройте книгу в читалке — сессии появятся здесь."
            )
            self.chart.set_data([], goal_minutes=self._goal_minutes, today=today.isoformat())
            self._build_calendar({}, today)
            self.books_table.setRowCount(0)
            self.recent_list.clear()
            return

        overview = reading_overview(
            sessions, today=today, goal_minutes=self._goal_minutes
        )
        self.summary_label.setText(
            f"Сегодня: {_format_duration(overview.today.seconds)}"
            f" · серия: {overview.streak} {_plural_days(overview.streak)}"
            f" · всего: {_format_duration(overview.total_seconds)}"
            f"\nСлов прочитано: {format_int(overview.total_words)}"
            f" · сессий: {overview.session_count}"
            f" · книг закончено: {overview.books_finished} из {overview.books_opened}"
            f" · дней с чтением: {overview.days_read}"
        )
        self.chart.set_data(
            reading_series(sessions, today=today, days=30),
            goal_minutes=self._goal_minutes,
            today=today.isoformat(),
        )
        self._build_calendar(daily_reading_stats(sessions), today)
        self._fill_books(sessions)
        self._fill_recent(sessions)

    def _fill_books(self, sessions: list[ReadingSession]) -> None:
        totals = book_reading_totals(sessions)
        ordered = sorted(totals.values(), key=lambda b: b.seconds, reverse=True)
        self.books_table.setRowCount(len(ordered))
        for row, book in enumerate(ordered):
            title = self._titles.get(book.key) or book.title or book.key
            if book.author and book.author not in title:
                title = f"{book.author} — {title}"  # автор из LoadedBook (#25)
            progress = (
                "закончена"
                if book.finished
                else f"{round(book.progress_fraction * 100)}%"
            )
            values = [
                title,
                _format_duration(book.seconds),
                format_int(book.words),
                str(book.sessions),
                progress,
            ]
            for column, text in enumerate(values):
                self.books_table.setItem(row, column, QTableWidgetItem(text))
        self.books_table.resizeColumnsToContents()

    def _fill_recent(self, sessions: list[ReadingSession]) -> None:
        self.recent_list.clear()
        for session in sorted(sessions, key=lambda s: s.ended_at, reverse=True)[:10]:
            title = self._titles.get(session.key) or session.title or session.path
            if session.author and session.author not in title:
                title = f"{session.author} — {title}"
            moment = parse_iso_datetime(session.ended_at)
            stamp = moment.strftime("%d.%m %H:%M") if moment else session.ended_at
            self.recent_list.addItem(
                f"{stamp} — {title}: {_format_duration(session.active_seconds)}"
                f" · {format_int(session.words_read)} слов"
            )

    # --- Календарь-теплокарта --------------------------------------------------

    def _build_calendar(self, daily: dict, today: date) -> None:
        # Очистить предыдущую сетку целиком.
        layout = self._calendar_layout
        while layout.count():
            child = layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()

        grid_host = QWidget()
        grid = QVBoxLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(2)

        header = QGridLayout()
        for column, weekday in enumerate(("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")):
            label = QLabel(weekday)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            header.addWidget(label, 0, column)
        grid.addLayout(header)

        first_day = today - timedelta(days=today.weekday() + 28)
        reference = float(self._goal_minutes) if self._goal_minutes > 0 else 60.0
        for week in range(5):
            row = QGridLayout()
            for weekday in range(7):
                day = first_day + timedelta(days=week * 7 + weekday)
                cell = QLabel()
                cell.setAlignment(Qt.AlignmentFlag.AlignCenter)
                cell.setMinimumHeight(34)
                if day > today:
                    cell.setText("")
                else:
                    stats = daily.get(day.isoformat())
                    minutes = round(stats.minutes) if stats else 0
                    cell.setText(f"{day.day}\n{minutes} мин" if minutes else f"{day.day}")
                    intensity = min(1.0, minutes / reference) if minutes else 0.0
                    red = int(42 + (76 - 42) * intensity)
                    green = int(42 + (140 - 42) * intensity)
                    blue = int(42 + (63 - 42) * intensity)
                    border = (
                        "border: 2px solid #d9b23a; border-radius: 4px;"
                        if day == today
                        else "border-radius: 4px;"
                    )
                    cell.setStyleSheet(
                        f"background-color: rgb({red}, {green}, {blue}); {border}"
                    )
                row.addWidget(cell, 0, weekday)
            grid.addLayout(row)
        layout.addWidget(grid_host)
