# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Окно настроек: разделитель глав, тема, шрифт читалки.

Список шрифтов — живые семейства из ``QFontDatabase`` (системные +
встроенные Literata/PT Serif + импортированные пользователем); кнопка
«Импорт…» копирует .ttf/.otf/.ttc в папку ``fonts/`` рядом с конфигом.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.config import ConfigManager
from book_analyzer.ui.fonts import (
    ensure_fonts_registered,
    font_families,
    import_font_file,
)
from book_analyzer.ui.theme import THEMES, get_stylesheet

# Запасной список, если QFontDatabase не вернул ни одного семейства.
FONTS = [
    "Literata",
    "PT Serif",
    "Georgia",
    "Arial",
    "Times New Roman",
    "Verdana",
    "Courier New",
    "Consolas",
    "Segoe UI",
]


class SettingsDialog(QDialog):
    """Диалог настроек; ``save_and_apply()`` пишет в конфиг и закрывает диалог."""

    def __init__(
        self, config: ConfigManager, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._config = config
        ensure_fonts_registered(config)
        self.setObjectName("settingsDialog")
        self.setWindowTitle("Настройки")
        self.resize(400, 320)
        # Диалог — отдельное top-level окно: QSS главного окна до него не доходит.
        self.setStyleSheet(get_stylesheet(str(config.get("current_theme") or "Dark")))

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self.keyword_edit = QLineEdit(", ".join(config.get_keywords()))
        self.keyword_edit.setObjectName("keywordEdit")
        self.keyword_edit.setToolTip(
            "Одно слово или несколько через запятую: «глава, часть» (хранится списком).\n"
            "После слова допускаются номер, числительное («Глава первая») или римская цифра."
        )
        form.addRow("Разделитель глав:", self.keyword_edit)

        self.toc_mode_combo = QComboBox()
        self.toc_mode_combo.setObjectName("tocModeCombo")
        self.toc_mode_combo.setToolTip(
            "Как искать заголовки глав в .txt: авто-эвристика, только строки-маркеры, "
            "короткие строки между пустыми или регулярное выражение ниже."
        )
        for caption, mode in (
            ("Авто (маркеры с номером)", "auto"),
            ("Только строки-маркеры", "markers"),
            ("Строки между пустыми", "blank"),
            ("Регулярное выражение", "regex"),
        ):
            self.toc_mode_combo.addItem(caption, mode)
        current_mode = str(config.get("toc_mode") or "auto")
        mode_index = self.toc_mode_combo.findData(current_mode)
        self.toc_mode_combo.setCurrentIndex(max(mode_index, 0))
        form.addRow("Режим оглавления:", self.toc_mode_combo)

        self.toc_regex_edit = QLineEdit(str(config.get("toc_regex") or ""))
        self.toc_regex_edit.setObjectName("tocRegexEdit")
        self.toc_regex_edit.setToolTip(
            r"Шаблон строки заголовка для режима «Регулярное выражение», например: ^Глава\s+\d+\s*$"
        )
        self.toc_regex_edit.setPlaceholderText("^Глава\\s+\\d+\\s*$")
        form.addRow("Regex заголовков:", self.toc_regex_edit)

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

        font_row = QWidget()
        font_layout = QHBoxLayout(font_row)
        font_layout.setContentsMargins(0, 0, 0, 0)
        self.font_combo = QComboBox()
        self.font_combo.setObjectName("fontCombo")
        self.font_combo.addItems(font_families() or FONTS)
        current_font = str(config.get("font_family") or "Literata")
        index = self.font_combo.findText(current_font)
        if index < 0:
            # Семейство из конфига недоступно на этой машине (напр., Georgia
            # на Linux): не теряем его молча при сохранении, а показываем первым.
            self.font_combo.insertItem(0, current_font)
            index = 0
        self.font_combo.setCurrentIndex(index)
        font_layout.addWidget(self.font_combo)
        self.import_font_button = QPushButton("Импорт…")
        self.import_font_button.setObjectName("importFontButton")
        self.import_font_button.setToolTip("Импортировать .ttf/.otf/.ttc в папку шрифтов")
        self.import_font_button.clicked.connect(self._import_font_clicked)
        font_layout.addWidget(self.import_font_button)
        form.addRow("Шрифт текста:", font_row)

        self.font_size_spin = QSpinBox()
        self.font_size_spin.setObjectName("fontSizeSpin")
        self.font_size_spin.setRange(8, 40)
        try:
            self.font_size_spin.setValue(int(config.get("font_size") or 14))
        except (TypeError, ValueError):
            self.font_size_spin.setValue(14)
        form.addRow("Размер шрифта:", self.font_size_spin)

        self.line_spacing_spin = QSpinBox()
        self.line_spacing_spin.setObjectName("lineSpacingSpin")
        self.line_spacing_spin.setRange(90, 180)
        self.line_spacing_spin.setSuffix(" %")
        try:
            self.line_spacing_spin.setValue(int(config.get("line_spacing") or 120))
        except (TypeError, ValueError):
            self.line_spacing_spin.setValue(120)
        form.addRow("Интервал строк:", self.line_spacing_spin)

        self.save_button = QPushButton("Сохранить и применить")
        self.save_button.setObjectName("saveSettingsButton")
        self.save_button.clicked.connect(self.save_and_apply)
        layout.addWidget(self.save_button)

    def selected_theme(self) -> str:
        for theme, radio in self.theme_radios.items():
            if radio.isChecked():
                return theme
        return "Dark"

    def add_custom_font_file(self, source: str | Path) -> list[str]:
        """Импортировать файл шрифта и отразить семейства в комбобоксе."""
        families = import_font_file(source, self._config.fonts_dir)
        for family in families:
            if self.font_combo.findText(family) < 0:
                self.font_combo.addItem(family)
        if families:
            self.font_combo.setCurrentText(families[0])
        return families

    def _import_font_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Импортировать шрифт",
            "",
            "Font Files (*.ttf *.otf *.ttc);;All Files (*)",
        )
        if not path:
            return
        try:
            self.add_custom_font_file(path)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Шрифт", str(exc))

    def save_and_apply(self) -> None:
        """Сохранить все поля в конфиг одним обновлением файла.

        Пустой разделитель глав не затирает прежний: с пустым keyword
        разбиение на главы деградирует до бессмысленного шаблона.
        """
        keywords = [
            part.strip()
            for part in self.keyword_edit.text().replace(";", ",").split(",")
            if part.strip()
        ] or self._config.get_keywords()
        self._config.set_many(
            {
                "keywords": keywords,
                "keyword": ", ".join(keywords),
                "toc_mode": str(self.toc_mode_combo.currentData() or "auto"),
                "toc_regex": self.toc_regex_edit.text().strip(),
                "current_theme": self.selected_theme(),
                "font_family": self.font_combo.currentText(),
                "font_size": self.font_size_spin.value(),
                "line_spacing": self.line_spacing_spin.value(),
            }
        )
        self.accept()
