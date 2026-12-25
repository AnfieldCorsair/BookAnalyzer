# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Менеджер коллекций библиотеки: переименовать, слить, удалить, пакетно назначить.

Диалог работает поверх ``LibraryStore`` напрямую (методы стора сами
сохраняют файл); после каждой операции вызывается ``on_changed`` —
главное окно перестраивает сетку и фильтр коллекций. Методы
``apply_*`` отделены от кнопок/диалогов ввода, чтобы логика была
тестируема без модальных окон.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from book_analyzer.library_store import LibraryStore


class CollectionManagerDialog(QDialog):
    """Коллекции слева (с числом книг), книги справа с пакетным назначением."""

    def __init__(
        self,
        library: LibraryStore,
        on_changed: Callable[[], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Коллекции")
        self.setObjectName("collectionManagerDialog")
        self.resize(640, 420)
        self._library = library
        self._on_changed = on_changed

        layout = QVBoxLayout(self)

        columns = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("Коллекции"))
        self.collection_list = QListWidget()
        self.collection_list.setObjectName("collectionList")
        self.collection_list.itemSelectionChanged.connect(self._sync_book_list)
        left.addWidget(self.collection_list)
        self.rename_button = QPushButton("Переименовать…")
        self.rename_button.setObjectName("renameCollectionButton")
        self.rename_button.clicked.connect(self._on_rename_clicked)
        left.addWidget(self.rename_button)
        self.merge_button = QPushButton("Объединить с…")
        self.merge_button.setObjectName("mergeCollectionButton")
        self.merge_button.clicked.connect(self._on_merge_clicked)
        left.addWidget(self.merge_button)
        self.delete_button = QPushButton("Удалить коллекцию")
        self.delete_button.setObjectName("deleteCollectionButton")
        self.delete_button.clicked.connect(self._on_delete_clicked)
        left.addWidget(self.delete_button)
        columns.addLayout(left)

        right = QVBoxLayout()
        right.addWidget(QLabel("Книги (можно несколько)"))
        self.book_list = QListWidget()
        self.book_list.setObjectName("collectionBookList")
        self.book_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        right.addWidget(self.book_list)
        assign_row = QHBoxLayout()
        self.collection_edit = QLineEdit()
        self.collection_edit.setObjectName("assignCollectionEdit")
        self.collection_edit.setPlaceholderText("Коллекция для выбранных книг…")
        assign_row.addWidget(self.collection_edit)
        self.assign_button = QPushButton("Назначить выбранным")
        self.assign_button.setObjectName("assignCollectionButton")
        self.assign_button.clicked.connect(self._on_assign_clicked)
        assign_row.addWidget(self.assign_button)
        right.addLayout(assign_row)
        columns.addLayout(right)
        layout.addLayout(columns)

        self.close_button = QPushButton("Закрыть")
        self.close_button.clicked.connect(self.accept)
        layout.addWidget(self.close_button)
        self.refresh()

    # --- данные -------------------------------------------------------

    def _selected_collection(self) -> str:
        item = self.collection_list.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "")

    def _selected_book_ids(self) -> list[str]:
        return [
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in self.book_list.selectedItems()
            if item.data(Qt.ItemDataRole.UserRole)
        ]

    def _counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for record in self._library.list_books():
            if record.collection:
                counts[record.collection] = counts.get(record.collection, 0) + 1
        return counts

    def refresh(self, *, keep_collection: str | None = None) -> None:
        """Перестроить списки; ``keep_collection`` — после переименования/слияния."""
        selected = keep_collection or self._selected_collection()
        counts = self._counts()
        self.collection_list.clear()
        for name in sorted(counts, key=str.casefold):
            item = QListWidgetItem(f"{name} ({counts[name]})")
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.collection_list.addItem(item)
        # Текст пункта — «имя (число)», поэтому выбираем по UserRole.
        for row in range(self.collection_list.count()):
            item = self.collection_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == selected:
                self.collection_list.setCurrentItem(item)
                break
        self._sync_book_list()

    def _sync_book_list(self) -> None:
        selected = self._selected_collection()
        self.book_list.clear()
        for record in self._library.list_books("title"):
            item = QListWidgetItem(
                record.title or record.path.rsplit("/", 1)[-1]
            )
            item.setData(Qt.ItemDataRole.UserRole, record.book_id)
            if selected and record.collection == selected:
                item.setSelected(True)
            self.book_list.addItem(item)

    def _notify(self) -> None:
        if self._on_changed is not None:
            self._on_changed()

    # --- операции (тестируемая логика) --------------------------------

    def apply_rename(self, old: str, new: str) -> int:
        changed = self._library.rename_collection(old, new)
        self.refresh(keep_collection=new.strip())
        self._notify()
        return changed

    def apply_merge(self, source: str, target: str) -> int:
        changed = self._library.merge_collection(source, target)
        self.refresh(keep_collection=target.strip())
        self._notify()
        return changed

    def apply_delete(self, name: str) -> int:
        changed = self._library.delete_collection(name)
        self.refresh()
        self._notify()
        return changed

    def apply_bulk_assign(self, book_ids: list[str], collection: str) -> int:
        changed = self._library.set_collection_many(book_ids, collection)
        self.refresh()
        self._notify()
        return changed

    # --- кнопки --------------------------------------------------------

    def _on_rename_clicked(self) -> None:
        old = self._selected_collection()
        if not old:
            return
        new, accepted = QInputDialog.getText(
            self, "Переименовать коллекцию", "Новое название:", text=old
        )
        if accepted and new.strip() and new.strip() != old:
            self.apply_rename(old, new)

    def _on_merge_clicked(self) -> None:
        source = self._selected_collection()
        if not source:
            return
        others = [name for name in self._counts() if name != source]
        if not others:
            QMessageBox.information(
                self, "Объединить коллекции", "Других коллекций пока нет."
            )
            return
        target, accepted = QInputDialog.getItem(
            self, "Объединить коллекции", f"Слить «{source}» в:", others, 0, False
        )
        if accepted and target:
            self.apply_merge(source, target)

    def _on_delete_clicked(self) -> None:
        name = self._selected_collection()
        if not name:
            return
        answer = QMessageBox.question(
            self,
            "Удалить коллекцию",
            f"Убрать коллекцию «{name}» у всех книг? Сами книги останутся.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.apply_delete(name)

    def _on_assign_clicked(self) -> None:
        ids = self._selected_book_ids()
        if not ids:
            return
        self.apply_bulk_assign(ids, self.collection_edit.text())
