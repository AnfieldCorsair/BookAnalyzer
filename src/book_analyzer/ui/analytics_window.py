# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""«Лаборатория текста»: страница главного окна, шесть вкладок на QTabWidget.

Расчёты — ленивые: вкладка считается при первом показе, чтобы страница не
висла на больших книгах. Логика — ``book_analyzer.core.analysis``.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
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
    count_mentions,
    dialogue_balance,
    find_repetitions,
    group_micro_chapters,
    longest_sentences,
    parse_names,
    proofread,
    split_chapters,
    top_words,
    water_level,
    water_percentage,
)
from book_analyzer.ui.theme import resolve_theme

TAB_NAMES = ["Общее", "Слова", "Предложения", "Повторы", "Герои", "Корректор"]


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


class AnalyticsWindow(QWidget):
    """Страница «Лаборатории текста» по уже загруженному тексту книги."""

    back_requested = Signal()
    word_activated = Signal(str, bool)  # слово из топа частот -> поиск в читалке (слово, точная форма)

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
        self._loaded_tabs: set[int] = set()

        self.setObjectName("analyticsWindow")
        self._build_ui()

        self.tabs.currentChanged.connect(self._load_tab)
        self._load_tab(0)

    # --- Построение UI -------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        top_row = QHBoxLayout()
        self.back_button = QPushButton("← Книги")
        self.back_button.setObjectName("analyticsBackButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        top_row.addWidget(self.back_button)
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
        self.proofread_table = _read_only_table(
            "proofreadTable", ["Ошибка", "Строка", "Контекст"]
        )
        proofread_layout.addWidget(self.proofread_table)
        self.tabs.addTab(proofread_tab, "Корректор")

    # --- Ленивая загрузка вкладок -------------------------------------------

    def _load_tab(self, index: int) -> None:
        if index in self._loaded_tabs:
            return
        self._loaded_tabs.add(index)
        if index == 0:
            self._load_general()
        elif index == 1:
            self._load_words()
        elif index == 2:
            self._load_sentences()
        elif index == 3:
            self._load_repetitions()
        elif index == 5:
            self._load_proofread()
        # «Герои» (4) считаются по кнопке — загрузка пустая.

    def _load_general(self) -> None:
        balance = dialogue_balance(self._text)
        self.author_label.setText(f"Авторский текст: {balance.author_percent:.1f}%")
        self.dialogue_label.setText(f"Диалоги: {balance.dialogue_percent:.1f}%")
        self.balance_bar.set_percents(balance.author_percent)
        percent = water_percentage(self._text)
        self.water_label.setText(f"Процент стоп-слов: {percent:.1f}%")
        self.water_level_label.setText(water_level(percent))

    def _load_words(self) -> None:
        for item in top_words(self._text):
            _add_row(self.words_table, [item.word, str(item.count)])
        self.words_table.resizeColumnsToContents()

    def _load_sentences(self) -> None:
        for sentence in longest_sentences(self._chapters):
            _add_row(
                self.sentences_table,
                [str(sentence.word_count), sentence.chapter_title, sentence.preview],
            )
            row = self.sentences_table.rowCount() - 1
            self.sentences_table.item(row, 0).setData(
                Qt.ItemDataRole.UserRole, sentence.text
            )
        self.sentences_table.resizeColumnsToContents()

    def _load_repetitions(self) -> None:
        for rep in find_repetitions(self._chapters):
            _add_row(self.repetitions_table, [rep.chapter_title, rep.word, rep.context])
        self.repetitions_table.resizeColumnsToContents()

    def _load_proofread(self) -> None:
        for issue in proofread(self._text):
            _add_row(
                self.proofread_table,
                [issue.kind, str(issue.line_number), issue.context],
            )
        self.proofread_table.resizeColumnsToContents()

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

    def run_heroes_analysis(self) -> None:
        """Пересчитать таблицу «Герои» по именам из поля ввода."""
        names = parse_names(self.heroes_edit.text())
        if not names:
            return
        if not self.heroes_exact_box.isChecked():
            mode = "substring"
        elif self.heroes_morpho_box.isChecked():
            mode = "morphology"
        else:
            mode = "exact"
        table = count_mentions(self._chapters, names, mode)
        self.heroes_table.setColumnCount(1 + len(names))
        self.heroes_table.setHorizontalHeaderLabels(["Глава", *names])
        heroes_header = self.heroes_table.horizontalHeader()
        for column in range(1 + len(names)):
            mode = (
                QHeaderView.ResizeMode.Stretch
                if column == 0
                else QHeaderView.ResizeMode.ResizeToContents
            )
            heroes_header.setSectionResizeMode(column, mode)
        self.heroes_table.setRowCount(0)
        for row_data in table.rows:
            _add_row(
                self.heroes_table,
                [row_data.chapter_title, *[str(c) for c in row_data.counts]],
            )
        self.heroes_table.resizeColumnsToContents()
