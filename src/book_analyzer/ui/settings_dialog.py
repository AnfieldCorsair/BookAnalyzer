# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Окно настроек: разделитель глав, тема, шрифт читалки.

Список шрифтов — живые семейства из ``QFontDatabase`` (системные +
встроенные Literata/PT Serif + импортированные пользователем); кнопка
«Импорт…» копирует .ttf/.otf/.ttc в папку ``fonts/`` рядом с конфигом.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from book_analyzer.config import DEFAULT_THEMES, ConfigManager
from book_analyzer.ui.fonts import (
    apply_interface_font,
    ensure_fonts_registered,
    font_families,
    font_supports_cyrillic,
    import_font_file,
    set_combo_font_previews,
)
from book_analyzer.ui.theme import THEMES, get_stylesheet, resolve_theme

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
        self.resize(440, 640)
        # Диалог — отдельное top-level окно: QSS главного окна до него не доходит.
        self.setStyleSheet(get_stylesheet(str(config.get("current_theme") or "Dark")))

        layout = QVBoxLayout(self)
        # Контент — в скролле: с редактором шорткатов форма выше окна (#27-аудит).
        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        # Фон скролл-области — в цвет темы: QSS красит только сам QDialog,
        # а вложенные виджеты рисуются системной палитрой (светлой) —
        # светлые подписи темы тонули на белом фоне контента.
        theme_bg = DEFAULT_THEMES[
            resolve_theme(str(config.get("current_theme") or "Dark"))
        ]["bg_main"]
        for styled in (content, scroll.viewport()):
            styled.setAutoFillBackground(True)
            palette = styled.palette()
            palette.setColor(QPalette.ColorRole.Window, QColor(theme_bg))
            styled.setPalette(palette)
        form = QFormLayout()
        content_layout.addLayout(form)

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
        set_combo_font_previews(self.font_combo)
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

        self.interface_font_size_spin = QSpinBox()
        self.interface_font_size_spin.setObjectName("interfaceFontSizeSpin")
        self.interface_font_size_spin.setRange(0, 24)
        self.interface_font_size_spin.setToolTip(
            "Размер шрифта всего интерфейса приложения; 0 — системный размер"
        )
        try:
            self.interface_font_size_spin.setValue(
                int(config.get("interface_font_size") or 0)
            )
        except (TypeError, ValueError):
            self.interface_font_size_spin.setValue(0)
        form.addRow("Размер интерфейса:", self.interface_font_size_spin)

        # Редактор горячих клавиш читалки (#26): по одной основной
        # последовательности на действие; пусто — действие отключено,
        # кнопка «Сбросить» возвращает дефолты карты читалки.
        from book_analyzer.ui.reader_window import (
            READER_SHORTCUT_DEFAULTS,
            READER_SHORTCUT_LABELS,
            load_reader_shortcuts,
        )

        shortcuts_title = QLabel("Горячие клавиши читалки:")
        shortcuts_title.setObjectName("shortcutsTitle")
        content_layout.addWidget(shortcuts_title)
        shortcuts_form = QFormLayout()
        content_layout.addLayout(shortcuts_form)
        current_shortcuts = load_reader_shortcuts(config)
        self.shortcut_edits: dict[str, QKeySequenceEdit] = {}
        for action, label in READER_SHORTCUT_LABELS.items():
            edit = QKeySequenceEdit()
            edit.setObjectName(f"shortcutEdit_{action}")
            bound = sorted(current_shortcuts.get(action, ()))
            if bound:
                edit.setKeySequence(QKeySequence(bound[0]))
            edit.setToolTip(
                "Основная последовательность действия; пустое поле отключает "
                "действие. По умолчанию: "
                + ", ".join(READER_SHORTCUT_DEFAULTS[action])
            )
            shortcuts_form.addRow(f"{label}:", edit)
            self.shortcut_edits[action] = edit
        self.shortcuts_reset_button = QPushButton("Сбросить горячие клавиши")
        self.shortcuts_reset_button.setObjectName("shortcutsResetButton")
        self.shortcuts_reset_button.clicked.connect(self._reset_shortcuts)
        content_layout.addWidget(self.shortcuts_reset_button)
        content_layout.addStretch(1)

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
        """Импортировать файл шрифта и отразить семейства в комбобоксе.

        Шрифт без кириллицы импортируется как есть, но предупреждаем:
        русский текст книги в нём заменяется системной подменой.
        """
        families = import_font_file(source, self._config.fonts_dir)
        for family in families:
            if self.font_combo.findText(family) < 0:
                self.font_combo.addItem(family)
        if families:
            set_combo_font_previews(self.font_combo)
            self.font_combo.setCurrentText(families[0])
            if not font_supports_cyrillic(source):
                QMessageBox.warning(
                    self,
                    "Шрифт без кириллицы",
                    f"Шрифт «{families[0]}» не содержит кириллических глифов: "
                    "русский текст будет заменяться системным шрифтом "
                    "или показываться пустыми квадратами. "
                    "Для книг на русском лучше выбрать гарнитуру с кириллицей.",
                )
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

    def _reset_shortcuts(self) -> None:
        """Вернуть редакторы к дефолтной карте читалки (сохранится при «Сохранить»)."""
        from book_analyzer.ui.reader_window import READER_SHORTCUT_DEFAULTS

        for action, edit in self.shortcut_edits.items():
            defaults = READER_SHORTCUT_DEFAULTS[action]
            edit.setKeySequence(QKeySequence(defaults[0]) if defaults else QKeySequence())

    def _collected_shortcuts(self) -> dict[str, list[str]]:
        """Действие → [последовательность] или [] при пустом редакторе."""
        collected: dict[str, list[str]] = {}
        for action, edit in self.shortcut_edits.items():
            text = edit.keySequence().toString(
                QKeySequence.SequenceFormat.PortableText
            )
            collected[action] = [text] if text else []
        return collected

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
                "interface_font_size": self.interface_font_size_spin.value(),
                "reader_shortcuts": self._collected_shortcuts(),
            }
        )
        error = getattr(self._config, "last_save_error", None)
        if error:
            QMessageBox.warning(
                self,
                "Настройки не сохранены",
                f"Не удалось записать конфиг:\n{error}\n\n"
                "Диалог остался открыт — можно попробовать ещё раз.",
            )
            return
        apply_interface_font(self.interface_font_size_spin.value() or None)
        self.accept()
