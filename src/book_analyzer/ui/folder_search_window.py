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

from pathlib import Path

from PySide6.QtCore import Qt, Signal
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
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.core import FolderSearchResult, search_folder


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

    _SNIPPET_LIMIT = 150

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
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

    def run_search(self) -> FolderSearchResult | None:
        """Найти запрос во всех текстовых файлах папки; вернуть результат или None."""
        folder = self.folder_edit.text().strip()
        query = self.query_edit.text().strip()
        self.results_list.clear()
        self.errors_edit.clear()
        self.set_errors_visible(False)
        if not query:
            self.summary_label.setText("Введите запрос.")
            return None
        if not Path(folder).is_dir():
            self.summary_label.setText("Папка недоступна — укажите существующую папку.")
            return None
        result = search_folder(
            folder,
            query,
            recursive=self.recursive_box.isChecked(),
            case_sensitive=self.case_box.isChecked(),
            whole_word=self.whole_word_box.isChecked(),
        )
        self._populate(result)
        return result

    def _populate(self, result: FolderSearchResult) -> None:
        current_path: str | None = None
        for hit in result.hits:
            if hit.file_path != current_path:
                current_path = hit.file_path
                count = result.file_counts.get(current_path, 0)
                header = QListWidgetItem(
                    f"{Path(current_path).name} — {count} "
                    f"{_plural_ru(count, ('совпадение', 'совпадения', 'совпадений'))}"
                    f" · {hit.format}"
                )
                header.setData(Qt.ItemDataRole.UserRole, None)
                header_font = QFont()
                header_font.setBold(True)
                header.setFont(header_font)
                self.results_list.addItem(header)
            prefix = hit.chapter_title or f"строка {hit.line_no}"
            snippet = hit.snippet
            if len(snippet) > self._SNIPPET_LIMIT:
                snippet = snippet[: self._SNIPPET_LIMIT] + "…"
            item = QListWidgetItem(f"{prefix}: {snippet}")
            item.setData(Qt.ItemDataRole.UserRole, (hit.file_path, hit.offset))
            self.results_list.addItem(item)

        summary = (
            f"Совпадений: {result.total_matches} "
            f"в {result.files_with_matches} файлах "
            f"(прочитано файлов: {result.files_searched})"
        )
        if result.truncated:
            summary += " · показаны не все совпадения"
        self.summary_label.setText(summary)

        if result.errors:
            self.errors_edit.setPlainText(
                "\n".join(f"{path} — {message}" for path, message in result.errors)
            )
            self.set_errors_visible(True)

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
