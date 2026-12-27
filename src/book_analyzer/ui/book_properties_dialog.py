# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Диалог «Свойства книги»: свои название, автор и обложка карточки (#56).

Правки — это оверрайды в записи библиотеки (`custom_title`/`custom_author`/
`custom_cover`): пустое поле или сброс возвращает значение, выведенное из
файла книги. Диалог только собирает значения; запись в стор делает
главное окно.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.core import BookRecord

_COVER_FILTER = "Изображения (*.jpg *.jpeg *.png *.gif *.webp *.bmp)"
_PREVIEW_SIZE = (96, 136)


class BookPropertiesDialog(QDialog):
    """Редактирование метаданных одной книги библиотеки."""

    def __init__(
        self,
        record: BookRecord,
        cover_pixmap: QPixmap | None = None,
        fallback_pixmap: QPixmap | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._record = record
        self._pending_cover: tuple[bytes, str] | None = None
        self._cover_cleared = False
        self._fallback_pixmap = fallback_pixmap
        self.setWindowTitle("Свойства книги")
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.title_edit = QLineEdit(record.display_title)
        self.title_edit.setToolTip("Пустое поле — название из файла книги")
        form.addRow("Название:", self.title_edit)
        self.author_edit = QLineEdit(record.display_author)
        self.author_edit.setToolTip("Пустое поле — автор из файла книги")
        form.addRow("Автор:", self.author_edit)
        layout.addLayout(form)

        derived_title = record.title or "—"
        derived_author = record.author or "не указан"
        layout.addWidget(QLabel(f"Из файла книги: «{derived_title}», автор — {derived_author}"))

        cover_row = QHBoxLayout()
        self.cover_preview = QLabel()
        self.cover_preview.setFixedSize(*_PREVIEW_SIZE)
        self.cover_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._show_pixmap(cover_pixmap)
        cover_row.addWidget(self.cover_preview)
        cover_buttons = QVBoxLayout()
        self.choose_cover_button = QPushButton("Выбрать обложку…")
        self.choose_cover_button.clicked.connect(self._choose_cover)
        cover_buttons.addWidget(self.choose_cover_button)
        self.reset_cover_button = QPushButton("Убрать свою обложку")
        self.reset_cover_button.setEnabled(bool(record.custom_cover))
        self.reset_cover_button.clicked.connect(self._reset_cover)
        cover_buttons.addWidget(self.reset_cover_button)
        cover_buttons.addStretch(1)
        cover_row.addLayout(cover_buttons)
        layout.addLayout(cover_row)

        self.reset_meta_button = QPushButton("Сбросить название и автора")
        self.reset_meta_button.clicked.connect(self._reset_meta)
        layout.addWidget(self.reset_meta_button)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText("Сохранить")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # --- превью обложки ------------------------------------------------------

    def _show_pixmap(self, pixmap: QPixmap | None) -> None:
        if pixmap is not None and not pixmap.isNull():
            self.cover_preview.setText("")
            self.cover_preview.setPixmap(pixmap)
        else:
            self.cover_preview.setPixmap(QPixmap())
            self.cover_preview.setText("Нет\nобложки")

    def _choose_cover(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Выберите файл обложки", "", _COVER_FILTER)
        if not path:
            return
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            QMessageBox.warning(self, "Обложка не прочитана", f"{path}:\n{exc}")
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(data):
            QMessageBox.warning(
                self, "Не изображение", "Этот файл нельзя показать как изображение."
            )
            return
        self._pending_cover = (data, Path(path).suffix.lower())
        self._cover_cleared = False
        self._show_pixmap(
            pixmap.scaled(
                *_PREVIEW_SIZE,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.reset_cover_button.setEnabled(True)

    def _reset_cover(self) -> None:
        self._pending_cover = None
        self._cover_cleared = True
        self._show_pixmap(self._fallback_pixmap)
        self.reset_cover_button.setEnabled(False)

    def _reset_meta(self) -> None:
        self.title_edit.setText(self._record.title)
        self.author_edit.setText(self._record.author)

    # --- результаты --------------------------------------------------------

    def custom_title(self) -> str:
        """Оверрайд названия: пусто — снова выведенное из файла."""
        value = self.title_edit.text().strip()
        if not value or value == self._record.title.strip():
            return ""
        return value

    def custom_author(self) -> str:
        """Оверрайд автора: пусто — снова выведенный из файла."""
        value = self.author_edit.text().strip()
        if not value or value == self._record.author.strip():
            return ""
        return value

    def cover_action(self) -> tuple[str, tuple[bytes, str] | None]:
        """Что сделать с обложкой: ``set`` (данные, расширение) / ``clear`` / ``keep``."""
        if self._pending_cover is not None:
            return "set", self._pending_cover
        if self._cover_cleared and self._record.custom_cover:
            return "clear", None
        return "keep", None
