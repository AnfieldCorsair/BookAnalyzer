# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Окно настроек: разделитель глав, тема, шрифт читалки."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.config import ConfigManager
from book_analyzer.ui.theme import get_stylesheet

FONTS = [
    "Georgia",
    "Arial",
    "Times New Roman",
    "Verdana",
    "Courier New",
    "Consolas",
    "Segoe UI",
]
THEMES = ["Dark", "Light", "Sepia"]


class SettingsDialog(QDialog):
    """Диалог настроек; ``save_and_apply()`` пишет в конфиг и закрывает диалог."""

    def __init__(
        self, config: ConfigManager, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._config = config
        self.setObjectName("settingsDialog")
        self.setWindowTitle("Настройки")
        self.resize(380, 260)
        # Диалог — отдельное top-level окно: QSS главного окна до него не доходит.
        self.setStyleSheet(get_stylesheet(str(config.get("current_theme") or "Dark")))

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self.keyword_edit = QLineEdit(str(config.get("keyword") or ""))
        self.keyword_edit.setObjectName("keywordEdit")
        form.addRow("Разделитель глав:", self.keyword_edit)

        theme_row = QWidget()
        theme_layout = QHBoxLayout(theme_row)
        theme_layout.setContentsMargins(0, 0, 0, 0)
        self.theme_radios: dict[str, QRadioButton] = {}
        current_theme = str(config.get("current_theme") or "Dark")
        for theme in THEMES:
            radio = QRadioButton(theme)
            radio.setObjectName(f"theme{theme}Radio")
            radio.setChecked(theme == current_theme)
            theme_layout.addWidget(radio)
            self.theme_radios[theme] = radio
        form.addRow("Тема оформления:", theme_row)

        self.font_combo = QComboBox()
        self.font_combo.setObjectName("fontCombo")
        self.font_combo.addItems(FONTS)
        index = self.font_combo.findText(str(config.get("font_family") or "Georgia"))
        if index >= 0:
            self.font_combo.setCurrentIndex(index)
        form.addRow("Шрифт текста:", self.font_combo)

        self.font_size_spin = QSpinBox()
        self.font_size_spin.setObjectName("fontSizeSpin")
        self.font_size_spin.setRange(8, 40)
        try:
            self.font_size_spin.setValue(int(config.get("font_size") or 14))
        except (TypeError, ValueError):
            self.font_size_spin.setValue(14)
        form.addRow("Размер шрифта:", self.font_size_spin)

        self.save_button = QPushButton("Сохранить и применить")
        self.save_button.setObjectName("saveSettingsButton")
        self.save_button.clicked.connect(self.save_and_apply)
        layout.addWidget(self.save_button)

    def selected_theme(self) -> str:
        for theme, radio in self.theme_radios.items():
            if radio.isChecked():
                return theme
        return "Dark"

    def save_and_apply(self) -> None:
        """Сохранить все поля в конфиг одним обновлением файла.

        Пустой разделитель глав не затирает прежний: с пустым keyword
        разбиение на главы деградирует до бессмысленного шаблона.
        """
        keyword = self.keyword_edit.text().strip() or str(
            self._config.get("keyword") or "глава"
        )
        self._config.set_many(
            {
                "keyword": keyword,
                "current_theme": self.selected_theme(),
                "font_family": self.font_combo.currentText(),
                "font_size": self.font_size_spin.value(),
            }
        )
        self.accept()
