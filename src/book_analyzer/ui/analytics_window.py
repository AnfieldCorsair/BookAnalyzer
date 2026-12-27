# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""«Лаборатория текста»: страница главного окна, шесть вкладок на QTabWidget.

Расчёты — фоновые (бета): при открытии страницы воркер считает все вкладки
(кроме «Героев» — она по кнопке) в отдельном потоке; страница заполняется
по готовности и не блокирует интерфейс на больших книгах. Логика —
``book_analyzer.core.analysis``.
"""

from __future__ import annotations

from typing import NamedTuple

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.config import DEFAULT_THEMES, ConfigManager
from book_analyzer.core import (
    Chapter,
    DialogueBalance,
    MentionTable,
    ProofreadIssue,
    Repetition,
    SentenceInfo,
    WordCount,
    count_mentions,
    dialogue_balance,
    find_repetitions,
    group_micro_chapters,
    longest_sentences,
    parse_names,
    proofread,
    split_chapters,
    water_and_top_words,
    water_level,
)
from book_analyzer.ui.theme import resolve_theme

TAB_NAMES = ["Общее", "Слова", "Предложения", "Повторы", "Герои", "Корректор"]

# Потолок строк таблиц «Повторы»/«Корректор»: ядро возвращает первые N
# записей и точный итог по книге (P0-5) — раньше на большой книге в таблицу
# вставлялись сотни тысяч строк, и окно надолго зависало.
ANALYTICS_ROW_LIMIT = 1000


class BalanceBar(QWidget):
    """Полоса баланса «авторский текст / диалоги» (проценты клампятся в 0..100)."""

    def __init__(self, theme_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("balanceBar")
        self.setMinimumHeight(28)
        palette = DEFAULT_THEMES.get(theme_name, DEFAULT_THEMES["Dark"])
        self._author_color = QColor(palette["btn_bg"])
        self._dialogue_color = QColor(palette["select_bg"])
        self._author_percent = 100.0

    def set_percents(self, author_percent: float) -> None:
        self._author_percent = author_percent
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        width = self.width()
        author = max(0.0, min(100.0, self._author_percent))
        author_width = round(width * author / 100)
        painter.fillRect(0, 0, author_width, self.height(), self._author_color)
        painter.fillRect(author_width, 0, width - author_width, self.height(), self._dialogue_color)
        painter.end()
        super().paintEvent(event)


def _read_only_table(
    object_name: str,
    headers: list[str],
    parent: QWidget | None = None,
    *,
    stretch_column: int | None = None,
) -> QTableWidget:
    """Таблица только для чтения; ``stretch_column`` (по умолчанию последняя)
    занимает остаток ширины, прочие — по содержимому."""
    table = QTableWidget(0, len(headers), parent)
    table.setObjectName(object_name)
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.verticalHeader().setVisible(False)
    stretch = (len(headers) - 1) if stretch_column is None else stretch_column
    header = table.horizontalHeader()
    for column in range(len(headers)):
        mode = (
            QHeaderView.ResizeMode.Stretch
            if column == stretch
            else QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(column, mode)
    return table


def _add_row(table: QTableWidget, values: list[str]) -> None:
    row = table.rowCount()
    table.insertRow(row)
    for column, value in enumerate(values):
        table.setItem(row, column, QTableWidgetItem(value))


def _format_total(value: int) -> str:
    """Число с пробелами между тысячами: 417200 -> «417 200»."""
    return f"{value:,}".replace(",", "\u00a0")


def _truncation_note(shown: int, total: int) -> str:
    """«Показаны первые N из M» для усечённых таблиц; пусто, если поместилось всё."""
    if total <= shown:
        return ""
    return f"Показаны первые {_format_total(shown)} из {_format_total(total)}"


class _AnalyticsBundle(NamedTuple):
    """Результат фонового расчёта всех вкладок одним проходом."""

    balance: DialogueBalance
    water_percent: float
    words: tuple[WordCount, ...]
    sentences: tuple[SentenceInfo, ...]
    repetitions: tuple[Repetition, ...]
    repetitions_total: int
    issues: tuple[ProofreadIssue, ...]
    issues_total: int


class _AnalyticsWorker(QThread):
    """Фоновый расчёт аналитики: bundle вкладок или «Герои» по кнопке.

    Отмена — ``requestInterruption()``: bundle проверяет флаг между этапами
    (этапы ядра монолитны, начавшийся этап дорабатывает до конца), герои —
    между главами через ``cancel_check`` в ``count_mentions``.
    """

    bundle_done = Signal(object)  # _AnalyticsBundle
    heroes_done = Signal(object)  # MentionTable
    failed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._job: tuple = ()

    def start_bundle(self, text: str, chapters: list[Chapter]) -> None:
        self._job = ("bundle", text, chapters)
        self.start()

    def start_heroes(
        self, chapters: list[Chapter], names: list[str], mode: str
    ) -> None:
        self._job = ("heroes", chapters, names, mode)
        self.start()

    def run(self) -> None:
        try:
            if self._job[0] == "bundle":
                _, text, chapters = self._job
                if self.isInterruptionRequested():
                    return
                balance = dialogue_balance(text)
                if self.isInterruptionRequested():
                    return
                # Водность и топ слов — одним проходом токенизации.
                water_percent, word_rows = water_and_top_words(text)
                if self.isInterruptionRequested():
                    return
                sentences = tuple(longest_sentences(chapters))
                if self.isInterruptionRequested():
                    return
                repetition_scan = find_repetitions(
                    chapters, limit=ANALYTICS_ROW_LIMIT
                )
                if self.isInterruptionRequested():
                    return
                issue_scan = proofread(text, limit=ANALYTICS_ROW_LIMIT)
                if self.isInterruptionRequested():
                    return
                self.bundle_done.emit(
                    _AnalyticsBundle(
                        balance=balance,
                        water_percent=water_percent,
                        words=tuple(word_rows),
                        sentences=sentences,
                        repetitions=repetition_scan.repetitions,
                        repetitions_total=repetition_scan.total,
                        issues=issue_scan.issues,
                        issues_total=issue_scan.total,
                    )
                )
            elif self._job[0] == "heroes":
                _, chapters, names, mode = self._job
                table = count_mentions(
                    chapters,
                    names,
                    mode,
                    cancel_check=self.isInterruptionRequested,
                )
                if not self.isInterruptionRequested():
                    self.heroes_done.emit(table)
        except InterruptedError:
            return
        except Exception as exc:  # noqa: BLE001 — обязаны доложить в UI, не падать
            self.failed.emit(str(exc))


class AnalyticsWindow(QWidget):
    """Страница «Лаборатории текста» по уже загруженному тексту книги."""

    back_requested = Signal()
    word_activated = Signal(str, bool)  # слово из топа частот -> поиск в читалке (слово, точная форма)
    analysis_ready = Signal()  # фоновый bundle применён ко всем вкладкам
    heroes_ready = Signal()  # таблица «Герои» пересчитана фоновым воркером

    def __init__(
        self,
        parent: QWidget | None,
        text: str,
        config: ConfigManager,
        *,
        chapters: list[Chapter] | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._text = text
        options = config.chapter_options()
        # EPUB приносит главы готовыми (по spine) — как в читалке;
        # .txt по-прежнему режется по настройкам оглавления из текста.
        raw_chapters = (
            list(chapters)
            if chapters
            else split_chapters(
                text,
                options["keyword"],
                mode=options["mode"],
                pattern=options["pattern"],
            )
        )
        self._chapters: list[Chapter] = group_micro_chapters(raw_chapters)
        self._bundle_state = "idle"  # idle|running|ready|failed|cancelled
        self._bundle_error = ""
        self._notice = ""
        self._heroes_running = False
        self._bundle_worker = _AnalyticsWorker(self)
        self._bundle_worker.bundle_done.connect(self._on_bundle_done)
        self._bundle_worker.failed.connect(self._on_bundle_failed)
        self._bundle_worker.finished.connect(self._on_bundle_finished)
        self._heroes_worker = _AnalyticsWorker(self)
        self._heroes_worker.heroes_done.connect(self._on_heroes_done)
        self._heroes_worker.failed.connect(self._on_heroes_failed)
        self._heroes_worker.finished.connect(self._on_heroes_finished)

        self.setObjectName("analyticsWindow")
        self._build_ui()
        self._start_bundle()

    # --- Построение UI -------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        top_row = QHBoxLayout()
        self.back_button = QPushButton("← Книги")
        self.back_button.setObjectName("analyticsBackButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        top_row.addWidget(self.back_button)
        self.status_label = QLabel("")
        self.status_label.setObjectName("analyticsStatusLabel")
        top_row.addWidget(self.status_label)
        self.cancel_button = QPushButton("Отменить")
        self.cancel_button.setObjectName("analyticsCancelButton")
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self._on_cancel_or_retry)
        top_row.addWidget(self.cancel_button)
        top_row.addStretch()
        layout.addLayout(top_row)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("analyticsTabs")
        layout.addWidget(self.tabs)

        # Вкладка «Общее»
        general = QWidget()
        general.setObjectName("generalTab")
        general_layout = QVBoxLayout(general)
        self.author_label = QLabel("Авторский текст: —")
        self.author_label.setObjectName("authorPercentLabel")
        self.dialogue_label = QLabel("Диалоги: —")
        self.dialogue_label.setObjectName("dialoguePercentLabel")
        theme = resolve_theme(str(self._config.get("current_theme") or "Dark"))
        self.balance_bar = BalanceBar(theme)
        general_layout.addWidget(self.author_label)
        general_layout.addWidget(self.dialogue_label)
        general_layout.addWidget(self.balance_bar)
        self.water_label = QLabel("Процент стоп-слов: —")
        self.water_label.setObjectName("waterPercentLabel")
        self.water_level_label = QLabel("")
        self.water_level_label.setObjectName("waterLevelLabel")
        general_layout.addWidget(self.water_label)
        general_layout.addWidget(self.water_level_label)
        general_layout.addStretch()
        self.tabs.addTab(general, "Общее")

        # Вкладка «Слова»
        words_tab = QWidget()
        words_tab.setObjectName("wordsTab")
        words_layout = QVBoxLayout(words_tab)
        self.words_table = _read_only_table("wordsTable", ["Слово", "Кол-во"], stretch_column=0)
        self.words_table.setToolTip("Клик по слову — найти его в книге")
        self.words_table.itemClicked.connect(self._on_word_clicked)
        words_layout.addWidget(self.words_table)
        # #22: одиночный клик вместо двойного; опция точной формы (целое слово)
        # против подстроки (все словоформы) — запоминается в конфиге.
        self.exact_word_box = QCheckBox("Точная форма слова")
        self.exact_word_box.setObjectName("analyticsExactWordBox")
        self.exact_word_box.setToolTip(
            "Находить только точную форму слова (целиком), а не все словоформы с этим корнем"
        )
        saved_exact = self._config.get("analytics_word_exact")
        self.exact_word_box.setChecked(True if saved_exact is None else bool(saved_exact))
        self.exact_word_box.toggled.connect(
            lambda checked: self._config.set("analytics_word_exact", bool(checked))
        )
        words_layout.addWidget(self.exact_word_box)
        self.tabs.addTab(words_tab, "Слова")

        # Вкладка «Предложения»
        sentences_tab = QWidget()
        sentences_tab.setObjectName("sentencesTab")
        sentences_layout = QVBoxLayout(sentences_tab)
        self.sentences_table = _read_only_table(
            "sentencesTable", ["Слов", "Глава", "Начало предложения"]
        )
        self.sentences_table.itemSelectionChanged.connect(self._on_sentence_selected)
        sentences_layout.addWidget(self.sentences_table)
        sentences_layout.addWidget(QLabel("Полный текст выбранного предложения:"))
        self.sentence_preview = QPlainTextEdit()
        self.sentence_preview.setObjectName("sentencePreview")
        self.sentence_preview.setReadOnly(True)
        self.sentence_preview.setMaximumHeight(160)
        sentences_layout.addWidget(self.sentence_preview)
        self.tabs.addTab(sentences_tab, "Предложения")

        # Вкладка «Повторы»
        repetitions_tab = QWidget()
        repetitions_tab.setObjectName("repetitionsTab")
        repetitions_layout = QVBoxLayout(repetitions_tab)
        self.repetitions_note = QLabel("")
        self.repetitions_note.setObjectName("repetitionsNote")
        repetitions_layout.addWidget(self.repetitions_note)
        self.repetitions_table = _read_only_table(
            "repetitionsTable", ["Глава", "Слово", "Контекст"]
        )
        repetitions_layout.addWidget(self.repetitions_table)
        self.tabs.addTab(repetitions_tab, "Повторы")

        # Вкладка «Герои»
        heroes_tab = QWidget()
        heroes_tab.setObjectName("heroesTab")
        heroes_layout = QVBoxLayout(heroes_tab)
        heroes_form = QHBoxLayout()
        heroes_form.addWidget(QLabel("Имена (через запятую):"))
        self.heroes_edit = QLineEdit("Химик, Сигнал")
        self.heroes_edit.setObjectName("heroesNameEdit")
        heroes_form.addWidget(self.heroes_edit)
        self.heroes_exact_box = QCheckBox("Точное слово")
        self.heroes_exact_box.setObjectName("heroesExactBox")
        self.heroes_exact_box.setToolTip(
            "Считать только целые слова, а не подстроки внутри других слов "
            "(«Сигнал» не найдётся в «Сигналке»). Выключено — прежний "
            "подстрочный подсчёт."
        )
        saved_heroes_exact = self._config.get("analytics_heroes_exact")
        self.heroes_exact_box.setChecked(
            True if saved_heroes_exact is None else bool(saved_heroes_exact)
        )
        self.heroes_exact_box.toggled.connect(self._on_heroes_mode_toggled)
        heroes_form.addWidget(self.heroes_exact_box)
        self.heroes_morpho_box = QCheckBox("Морфология")
        self.heroes_morpho_box.setObjectName("heroesMorphoBox")
        self.heroes_morpho_box.setToolTip(
            "Формы одного слова считаются одним именем: "
            "сигнал/сигнала/сигналом (лёгкий русский стемминг без словаря). "
            "Работает только при включённом «Точное слово»."
        )
        saved_heroes_morpho = self._config.get("analytics_heroes_morphology")
        self.heroes_morpho_box.setChecked(
            True if saved_heroes_morpho is None else bool(saved_heroes_morpho)
        )
        self.heroes_morpho_box.toggled.connect(self._on_heroes_mode_toggled)
        heroes_form.addWidget(self.heroes_morpho_box)
        self._sync_heroes_morpho_enabled()
        self.heroes_run_button = QPushButton("Анализ")
        self.heroes_run_button.setObjectName("heroesRunButton")
        self.heroes_run_button.clicked.connect(self.run_heroes_analysis)
        heroes_form.addWidget(self.heroes_run_button)
        heroes_layout.addLayout(heroes_form)
        self.heroes_table = _read_only_table("heroesTable", ["Глава"])
        heroes_layout.addWidget(self.heroes_table)
        self.tabs.addTab(heroes_tab, "Герои")

        # Вкладка «Корректор»
        proofread_tab = QWidget()
        proofread_tab.setObjectName("proofreadTab")
        proofread_layout = QVBoxLayout(proofread_tab)
        self.proofread_note = QLabel("")
        self.proofread_note.setObjectName("proofreadNote")
        proofread_layout.addWidget(self.proofread_note)
        self.proofread_table = _read_only_table(
            "proofreadTable", ["Ошибка", "Строка", "Контекст"]
        )
        proofread_layout.addWidget(self.proofread_table)
        self.tabs.addTab(proofread_tab, "Корректор")

    # --- Фоновый расчёт (бета) --------------------------------------------------
    # Раньше вкладки считались лениво и синхронно при первом показе; на
    # больших книгах страница подвисала. Теперь один воркер считает bundle
    # всех вкладок при открытии, второй — «Героев» по кнопке; статус-строка
    # показывает прогресс и даёт отменить/повторить.

    def _start_bundle(self) -> None:
        if self._bundle_worker.isRunning():
            return
        self._bundle_state = "running"
        self._bundle_error = ""
        self._notice = ""
        self._update_status()
        self._bundle_worker.start_bundle(self._text, self._chapters)

    def _on_bundle_done(self, bundle: _AnalyticsBundle) -> None:
        self._bundle_state = "ready"
        self._apply_bundle(bundle)
        self._update_status()
        self.analysis_ready.emit()

    def _on_bundle_failed(self, message: str) -> None:
        self._bundle_state = "failed"
        self._bundle_error = message
        self._update_status()

    def _on_bundle_finished(self) -> None:
        # Отмена пользователем: воркер вышел без bundle_done/failed.
        if self._bundle_state == "running":
            self._bundle_state = "cancelled"
            self._update_status()

    def _on_cancel_or_retry(self) -> None:
        if self._bundle_worker.isRunning():
            self._bundle_worker.requestInterruption()
        elif self._heroes_worker.isRunning():
            self._heroes_worker.requestInterruption()
        elif self._bundle_state in ("failed", "cancelled"):
            self._start_bundle()

    def _update_status(self) -> None:
        if self._bundle_state == "running":
            self.status_label.setText("Считаем аналитику…")
            self.cancel_button.setText("Отменить")
            self.cancel_button.setVisible(True)
        elif self._heroes_running:
            self.status_label.setText("Считаем «Героев»…")
            self.cancel_button.setText("Отменить")
            self.cancel_button.setVisible(True)
        elif self._bundle_state == "failed":
            self.status_label.setText(
                f"Не удалось посчитать аналитику: {self._bundle_error}"
            )
            self.cancel_button.setText("Повторить")
            self.cancel_button.setVisible(True)
        elif self._bundle_state == "cancelled":
            self.status_label.setText("Расчёт аналитики отменён.")
            self.cancel_button.setText("Повторить")
            self.cancel_button.setVisible(True)
        elif self._notice:
            self.status_label.setText(self._notice)
            self.cancel_button.setVisible(False)
        else:
            self.status_label.setText("")
            self.cancel_button.setVisible(False)

    def shutdown_background_work(self) -> None:
        """Остановить фоновые воркеры и дождаться их (перед удалением окна)."""
        for worker in (self._bundle_worker, self._heroes_worker):
            if worker.isRunning():
                worker.requestInterruption()
                worker.wait()

    def closeEvent(self, event) -> None:
        self.shutdown_background_work()
        super().closeEvent(event)

    def _apply_bundle(self, bundle: _AnalyticsBundle) -> None:
        self._apply_general(bundle)
        self._apply_words(bundle)
        self._apply_sentences(bundle)
        self._apply_repetitions(bundle)
        self._apply_proofread(bundle)

    def _apply_general(self, bundle: _AnalyticsBundle) -> None:
        balance = bundle.balance
        self.author_label.setText(f"Авторский текст: {balance.author_percent:.1f}%")
        self.dialogue_label.setText(f"Диалоги: {balance.dialogue_percent:.1f}%")
        self.balance_bar.set_percents(balance.author_percent)
        self.water_label.setText(f"Процент стоп-слов: {bundle.water_percent:.1f}%")
        self.water_level_label.setText(water_level(bundle.water_percent))

    def _apply_words(self, bundle: _AnalyticsBundle) -> None:
        for item in bundle.words:
            _add_row(self.words_table, [item.word, str(item.count)])
        self.words_table.resizeColumnsToContents()

    def _apply_sentences(self, bundle: _AnalyticsBundle) -> None:
        for sentence in bundle.sentences:
            _add_row(
                self.sentences_table,
                [str(sentence.word_count), sentence.chapter_title, sentence.preview],
            )
            row = self.sentences_table.rowCount() - 1
            self.sentences_table.item(row, 0).setData(
                Qt.ItemDataRole.UserRole, sentence.text
            )
        self.sentences_table.resizeColumnsToContents()

    def _apply_repetitions(self, bundle: _AnalyticsBundle) -> None:
        for rep in bundle.repetitions:
            _add_row(self.repetitions_table, [rep.chapter_title, rep.word, rep.context])
        self.repetitions_table.resizeColumnsToContents()
        self.repetitions_note.setText(
            _truncation_note(len(bundle.repetitions), bundle.repetitions_total)
        )

    def _apply_proofread(self, bundle: _AnalyticsBundle) -> None:
        for issue in bundle.issues:
            _add_row(
                self.proofread_table,
                [issue.kind, str(issue.line_number), issue.context],
            )
        self.proofread_table.resizeColumnsToContents()
        self.proofread_note.setText(
            _truncation_note(len(bundle.issues), bundle.issues_total)
        )

    # --- Действия ------------------------------------------------------------

    def _on_word_clicked(self, item) -> None:
        if item is not None:
            self.word_activated.emit(
                item.text(), self.exact_word_box.isChecked()
            )

    def _on_sentence_selected(self) -> None:
        rows = self.sentences_table.selectionModel().selectedRows()
        if not rows:
            return
        item = self.sentences_table.item(rows[0].row(), 0)
        if item is not None:
            full_text = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(full_text, str):
                self.sentence_preview.setPlainText(full_text)

    def _sync_heroes_morpho_enabled(self) -> None:
        self.heroes_morpho_box.setEnabled(self.heroes_exact_box.isChecked())

    def _on_heroes_mode_toggled(self, *_args: object) -> None:
        self._config.set(
            "analytics_heroes_exact", self.heroes_exact_box.isChecked()
        )
        self._config.set(
            "analytics_heroes_morphology", self.heroes_morpho_box.isChecked()
        )
        self._sync_heroes_morpho_enabled()
        if self.heroes_table.columnCount() > 1:
            self.run_heroes_analysis()

    def _set_heroes_controls_enabled(self, enabled: bool) -> None:
        self.heroes_edit.setEnabled(enabled)
        self.heroes_exact_box.setEnabled(enabled)
        self.heroes_morpho_box.setEnabled(
            enabled and self.heroes_exact_box.isChecked()
        )
        self.heroes_run_button.setEnabled(enabled)

    def run_heroes_analysis(self) -> None:
        """Запустить фоновый пересчёт «Героев» по именам из поля ввода."""
        if self._heroes_worker.isRunning():
            return
        names = parse_names(self.heroes_edit.text())
        if not names:
            return
        if not self.heroes_exact_box.isChecked():
            mode = "substring"
        elif self.heroes_morpho_box.isChecked():
            mode = "morphology"
        else:
            mode = "exact"
        self._notice = ""
        self._heroes_running = True
        self._set_heroes_controls_enabled(False)
        self._update_status()
        self._heroes_worker.start_heroes(self._chapters, names, mode)

    def _on_heroes_done(self, table: MentionTable) -> None:
        self._heroes_running = False
        self._set_heroes_controls_enabled(True)
        self._apply_heroes_table(table)
        self._update_status()
        self.heroes_ready.emit()

    def _on_heroes_failed(self, message: str) -> None:
        self._heroes_running = False
        self._set_heroes_controls_enabled(True)
        self._notice = f"«Герои»: не удалось посчитать — {message}"
        self._update_status()

    def _on_heroes_finished(self) -> None:
        # Отмена пользователем: воркер вышел без heroes_done/failed.
        if self._heroes_running:
            self._heroes_running = False
            self._set_heroes_controls_enabled(True)
            self._notice = "«Герои»: расчёт отменён."
            self._update_status()

    def _apply_heroes_table(self, table: MentionTable) -> None:
        names = table.names
        self.heroes_table.setColumnCount(1 + len(names))
        self.heroes_table.setHorizontalHeaderLabels(["Глава", *names])
        heroes_header = self.heroes_table.horizontalHeader()
        for column in range(1 + len(names)):
            resize_mode = (
                QHeaderView.ResizeMode.Stretch
                if column == 0
                else QHeaderView.ResizeMode.ResizeToContents
            )
            heroes_header.setSectionResizeMode(column, resize_mode)
        self.heroes_table.setRowCount(0)
        for row_data in table.rows:
            _add_row(
                self.heroes_table,
                [row_data.chapter_title, *[str(c) for c in row_data.counts]],
            )
        self.heroes_table.resizeColumnsToContents()
