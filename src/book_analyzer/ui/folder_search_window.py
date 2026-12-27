# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Поиск по открытой папке: все текстовые файлы, результаты по файлам.

Страница стека главного окна (как аналитика): папка + запрос + опции,
совпадения сгруппированы по файлам со счётчиками и сниппетами, ошибки
чтения — отдельным списком. Клик по совпадению эмитит ``hit_activated``
(путь, запрос, смещение, опции) — главное окно открывает файл в
читалке (книги — обычным путём, .md/.html/.docx/.odt/.rtf — извлечённым
текстом) и прыгает к месту. Движок — ``core.search.search_folder``.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.config import ConfigManager
from book_analyzer.core import (
    MAX_FOLDER_FILE_SIZE,
    FolderFileResult,
    FolderSearchResult,
    FolderSearchStarted,
    SearchHit,
    search_folder_stream,
)

logger = logging.getLogger(__name__)


class _FolderSearchWorker(QThread):
    """Фоновый потоковый поиск по папке (#23): события по файлам + итог.

    Частичные результаты приходят по мере готовности файлов; отмена —
    ``requestInterruption()`` (движок опрашивает его между файлами).
    """

    file_done = Signal(object)  # FolderFileResult
    total_found = Signal(int)  # всего файлов (первое событие потока, perf #13)
    failed = Signal(str)  # непойманное исключение движка: видимая ошибка вместо зависания
    finished_result = Signal(object)  # FolderSearchResult

    def __init__(self, search_params: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._search_params = search_params

    def run(self) -> None:
        result: FolderSearchResult | None = None
        try:
            for event in search_folder_stream(
                cancel_check=self.isInterruptionRequested,
                **self._search_params,
            ):
                if isinstance(event, FolderSearchResult):
                    result = event
                elif isinstance(event, FolderSearchStarted):
                    self.total_found.emit(event.total_files)
                else:
                    self.file_done.emit(event)
        except ValueError:
            # Пустой запрос отлавливается до старта потока; здесь — страховка.
            result = FolderSearchResult(
                hits=(), total_matches=0, files_searched=0, cancelled=True
            )
        except Exception as exc:  # P1-7: поток не должен умирать молча
            logger.exception("Поиск по папке упал в воркере")
            self.failed.emit(str(exc))
            return
        if result is None:
            result = FolderSearchResult(
                hits=(), total_matches=0, files_searched=0, cancelled=True
            )
        self.finished_result.emit(result)


def _plural_ru(count: int, forms: tuple[str, str, str]) -> str:
    """Русская plural-форма: forms = (1, 2–4, 5+), напр. («совпадение», …)."""
    if count % 10 == 1 and count % 100 != 11:
        return forms[0]
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return forms[1]
    return forms[2]


class FolderSearchWindow(QWidget):
    """Окно поиска по папке со всеми поддерживаемыми текстовыми форматами."""

    back_requested = Signal()
    # (путь файла, запрос, смещение совпадения, case_sensitive, whole_word)
    hit_activated = Signal(str, str, int, bool, bool)
    search_finished = Signal(object)  # FolderSearchResult (и при отмене)

    _SNIPPET_LIMIT = 150

    def __init__(
        self,
        parent: QWidget | None = None,
        config: ConfigManager | None = None,
    ) -> None:
        super().__init__(parent)
        # Имя корня страницы — для правила фона темы (bg_main): без него
        # страница красилась светлой системной палитрой поверх тёмной темы.
        self.setObjectName("folderSearchPage")
        self._config = config
        self._worker: _FolderSearchWorker | None = None
        self._files_total = 0
        self._files_seen = 0
        self._matches_so_far = 0
        self._errors_so_far: list[tuple[str, str]] = []
        layout = QVBoxLayout(self)

        header = QHBoxLayout()
        self.back_button = QPushButton("← Книги")
        self.back_button.setObjectName("folderSearchBackButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        header.addWidget(self.back_button)
        title = QLabel("Поиск по папке")
        title.setObjectName("folderSearchTitle")
        header.addWidget(title)
        header.addStretch()
        layout.addLayout(header)

        folder_row = QHBoxLayout()
        folder_row.addWidget(QLabel("Папка:"))
        self.folder_edit = QLineEdit()
        self.folder_edit.setObjectName("folderSearchFolderEdit")
        self.folder_edit.setPlaceholderText("Путь к папке с текстами")
        folder_row.addWidget(self.folder_edit)
        self.folder_browse_button = QPushButton("Папка…")
        self.folder_browse_button.setObjectName("folderSearchBrowseButton")
        self.folder_browse_button.clicked.connect(self._browse_folder)
        folder_row.addWidget(self.folder_browse_button)
        layout.addLayout(folder_row)

        query_row = QHBoxLayout()
        query_row.addWidget(QLabel("Запрос:"))
        self.query_edit = QLineEdit()
        self.query_edit.setObjectName("folderSearchQueryEdit")
        self.query_edit.setPlaceholderText("Слово или фраза из текста")
        self.query_edit.returnPressed.connect(self.run_search)
        query_row.addWidget(self.query_edit)
        self.run_button = QPushButton("Найти")
        self.run_button.setObjectName("folderSearchRunButton")
        self.run_button.clicked.connect(self.run_search)
        query_row.addWidget(self.run_button)
        self.recursive_box = QCheckBox("Рекурсивно")
        self.recursive_box.setObjectName("folderSearchRecursiveBox")
        self.recursive_box.setChecked(True)
        query_row.addWidget(self.recursive_box)
        self.case_box = QCheckBox("Регистр")
        self.case_box.setObjectName("folderSearchCaseBox")
        query_row.addWidget(self.case_box)
        self.whole_word_box = QCheckBox("Целиком")
        self.whole_word_box.setObjectName("folderSearchWholeWordBox")
        query_row.addWidget(self.whole_word_box)
        # #23: порог потокового поиска по файлам (МБ; 0 — без порога-скипа:
        # текстовые ищутся потоково на любом размере, прочие — целиком).
        query_row.addWidget(QLabel("Лимит файла, МБ:"))
        self.file_limit_spin = QSpinBox()
        self.file_limit_spin.setObjectName("folderSearchFileLimitSpin")
        self.file_limit_spin.setRange(0, 4096)
        saved_limit = (
            self._config.get("folder_search_file_limit_mb") if self._config else None
        )
        self.file_limit_spin.setValue(
            int(saved_limit)
            if isinstance(saved_limit, (int, float))
            else MAX_FOLDER_FILE_SIZE // (1024 * 1024)
        )
        self.file_limit_spin.setToolTip(
            "Файлы крупнее лимита: текстовые (.txt/.md/.html) ищутся "
            "потоково по кускам без загрузки в память"
        )
        if self._config is not None:
            self.file_limit_spin.valueChanged.connect(
                lambda value: self._config.set(
                    "folder_search_file_limit_mb", value
                )
            )
        query_row.addWidget(self.file_limit_spin)
        self.cancel_button = QPushButton("Отменить")
        self.cancel_button.setObjectName("folderSearchCancelButton")
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self._cancel_search)
        query_row.addWidget(self.cancel_button)
        layout.addLayout(query_row)

        self.summary_label = QLabel("Укажите папку и запрос, затем нажмите «Найти».")
        self.summary_label.setObjectName("folderSearchSummary")
        layout.addWidget(self.summary_label)

        self.results_list = QListWidget()
        self.results_list.setObjectName("folderSearchResults")
        self.results_list.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self.results_list)

        self.errors_label = QLabel("Пропущенные файлы:")
        self.errors_label.setObjectName("folderSearchErrorsLabel")
        layout.addWidget(self.errors_label)
        self.errors_edit = QTextEdit()
        self.errors_edit.setObjectName("folderSearchErrors")
        self.errors_edit.setReadOnly(True)
        self.errors_edit.setMaximumHeight(90)
        layout.addWidget(self.errors_edit)
        self.set_errors_visible(False)

    # --- Действия ------------------------------------------------------------

    def set_folder(self, folder: str | Path) -> None:
        self.folder_edit.setText(str(folder))

    def _browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Выбрать папку", self.folder_edit.text().strip()
        )
        if chosen:
            self.folder_edit.setText(chosen)

    def set_errors_visible(self, visible: bool) -> None:
        self.errors_label.setVisible(visible)
        self.errors_edit.setVisible(visible)

    def run_search(self) -> bool:
        """Запустить фоновый потоковый поиск по папке (#23).

        Возвращает True, если поиск стартовал; False — невалидный ввод
        (пустой запрос / недоступная папка), итог придёт сигналом
        ``search_finished``. Частичные результаты дописываются по мере
        готовности файлов, прогресс — в сводке.
        """
        folder = self.folder_edit.text().strip()
        query = self.query_edit.text().strip()
        self.results_list.clear()
        self.errors_edit.clear()
        self.set_errors_visible(False)
        if not query:
            self.summary_label.setText("Введите запрос.")
            return False
        if not Path(folder).is_dir():
            self.summary_label.setText("Папка недоступна — укажите существующую папку.")
            return False
        if self._worker is not None and self._worker.isRunning():
            self._worker.requestInterruption()
            self._worker.wait()
        limit_mb = self.file_limit_spin.value()
        max_file_size = (
            1 << 62 if limit_mb == 0 else limit_mb * 1024 * 1024
        )
        recursive = self.recursive_box.isChecked()
        # Знаменатель прогресса сообщает воркер первым событием потока
        # (perf #13): UI больше не обходит папку сам, а ядро — второй раз.
        self._files_total = 0
        self._files_seen = 0
        self._matches_so_far = 0
        self._errors_so_far = []
        self.summary_label.setText("Поиск…")
        self.run_button.setEnabled(False)
        self.cancel_button.setVisible(True)
        worker = _FolderSearchWorker(
            {
                "folder": folder,
                "query": query,
                "recursive": recursive,
                "case_sensitive": self.case_box.isChecked(),
                "whole_word": self.whole_word_box.isChecked(),
                "max_file_size": max_file_size,
            },
            self,
        )
        worker.file_done.connect(self._on_file_done)
        worker.total_found.connect(self._on_total_found)
        worker.failed.connect(self._on_search_failed)
        worker.finished_result.connect(self._on_search_finished)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()
        return True

    def _cancel_search(self) -> None:
        """Отменить идущий поиск: частичные результаты остаются на экране."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.requestInterruption()
            self.cancel_button.setEnabled(False)
            self.summary_label.setText("Отмена…")

    def _append_file_block(
        self, file_path: str, hits: tuple[SearchHit, ...], count: int
    ) -> None:
        """Заголовок файла со счётчиком + строки его совпадений."""
        fmt = hits[0].format if hits else ""
        header = QListWidgetItem(
            f"{Path(file_path).name} — {count} "
            f"{_plural_ru(count, ('совпадение', 'совпадения', 'совпадений'))}"
            f" · {fmt}"
        )
        header.setData(Qt.ItemDataRole.UserRole, None)
        header_font = QFont()
        header_font.setBold(True)
        header.setFont(header_font)
        self.results_list.addItem(header)
        for hit in hits:
            prefix = hit.chapter_title or f"строка {hit.line_no}"
            snippet = hit.snippet
            if len(snippet) > self._SNIPPET_LIMIT:
                snippet = snippet[: self._SNIPPET_LIMIT] + "…"
            item = QListWidgetItem(f"{prefix}: {snippet}")
            item.setData(Qt.ItemDataRole.UserRole, (hit.file_path, hit.offset))
            self.results_list.addItem(item)

    def _progress_text(self) -> str:
        if self._files_total:
            return f"{self._files_seen}/{self._files_total}"
        return f"{self._files_seen}/…"

    def _on_total_found(self, total: int) -> None:
        """Воркер сообщил размер списка файлов — знаменатель прогресса."""
        self._files_total = total
        if self._matches_so_far or self._files_seen:
            self.summary_label.setText(
                f"Найдено совпадений: {self._matches_so_far} "
                f"· прочитано файлов: {self._progress_text()}"
            )
        else:
            self.summary_label.setText(
                f"Поиск… прочитано файлов: {self._progress_text()}"
            )

    def _on_search_failed(self, message: str) -> None:
        """Движок упал в воркере: сброс состояния и видимая ошибка (P1-7)."""
        self._worker = None
        self.run_button.setEnabled(True)
        self.cancel_button.setVisible(False)
        self.cancel_button.setEnabled(True)
        self.summary_label.setText(f"Ошибка поиска: {message}")
        self.errors_edit.setPlainText(f"Поиск прерван: {message}")
        self.set_errors_visible(True)

    def _on_file_done(self, event: FolderFileResult) -> None:
        """Частичный результат одного файла: дописать блок и обновить прогресс."""
        self._files_seen += 1
        if event.error:
            self._errors_so_far.append((event.file_path, event.error))
        elif event.count:
            self._matches_so_far += event.count
            self._append_file_block(event.file_path, event.hits, event.count)
        self.summary_label.setText(
            f"Найдено совпадений: {self._matches_so_far} "
            f"· прочитано файлов: {self._progress_text()}"
        )

    def _on_search_finished(self, result: FolderSearchResult) -> None:
        self._worker = None
        self.run_button.setEnabled(True)
        self.cancel_button.setVisible(False)
        self.cancel_button.setEnabled(True)
        summary = (
            f"Совпадений: {result.total_matches} "
            f"в {result.files_with_matches} файлах "
            f"(прочитано файлов: {result.files_searched})"
        )
        if result.truncated:
            summary += " · показаны не все совпадения"
        if result.cancelled:
            summary += " · поиск отменён, показаны частичные результаты"
        self.summary_label.setText(summary)
        if result.errors:
            self.errors_edit.setPlainText(
                "\n".join(f"{path} — {message}" for path, message in result.errors)
            )
            self.set_errors_visible(True)
        else:
            self.errors_edit.clear()
            self.set_errors_visible(False)
        self.search_finished.emit(result)

    def closeEvent(self, event) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.requestInterruption()
            self._worker.wait(2000)
        super().closeEvent(event)

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if not (isinstance(data, tuple) and len(data) == 2):
            return
        path, offset = data
        self.hit_activated.emit(
            str(path),
            self.query_edit.text().strip(),
            int(offset),
            self.case_box.isChecked(),
            self.whole_word_box.isChecked(),
        )
