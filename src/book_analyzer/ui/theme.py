# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""QSS-темы Dark/Light/Sepia (+Auto) на основе палитр legacy-`ConfigManager`."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from book_analyzer.config import DEFAULT_THEMES

THEMES = ["Dark", "Light", "Sepia", "Auto"]


def resolve_theme(theme_name: str) -> str:
    """Конкретная тема для ``Auto``/неизвестной.

    ``Auto`` следует системной цветовой схеме (`QStyleHints.colorScheme`,
    Qt ≥ 6.8): Light → Light, Dark (и отсутствие предпочтения) → Dark.
    Неизвестное имя откатывается к Dark, как в legacy.
    """
    if theme_name in DEFAULT_THEMES:
        return theme_name
    if theme_name == "Auto":
        app = QApplication.instance()
        if app is not None:
            try:
                scheme = app.styleHints().colorScheme()
            except AttributeError:  # Qt без QStyleHints.colorScheme
                return "Dark"
            # В PySide6 значение enum не доступно через класс QStyleHints —
            # сравниваем по имени (Light/Dark/Unknown).
            scheme_name = getattr(scheme, "name", "") or str(scheme).rsplit(".", 1)[-1]
            return "Light" if scheme_name == "Light" else "Dark"
        return "Dark"
    return "Dark"


def get_stylesheet(theme_name: str) -> str:
    """Стиль приложения для темы; неизвестная тема откатывается к Dark."""
    c = DEFAULT_THEMES[resolve_theme(theme_name)]
    return f"""
QMainWindow, QDialog {{
    background-color: {c['bg_main']};
    color: {c['fg_main']};
}}
QWidget#readerWindow, QWidget#readerToolbar, QWidget#readerNav,
QWidget#readerProgressRow, QWidget#homePage, QWidget#tocPane,
QWidget#analyticsWindow, QWidget#folderSearchPage,
QWidget#readingStatsPage {{
    background-color: {c['bg_main']};
}}
QLabel {{
    background-color: transparent;
    color: {c['fg_main']};
}}
QPushButton {{
    background-color: {c['btn_bg']};
    color: {c['btn_fg_active']};
    border: 1px solid {c['scrollbar']};
    border-radius: 6px;
    padding: 6px 14px;
}}
QPushButton:hover {{
    background-color: {c['select_bg']};
    color: #ffffff;
}}
QPushButton:disabled {{
    color: {c['btn_fg']};
}}
QPushButton#primaryButton {{
    background-color: {c['select_bg']};
    color: #ffffff;
    font-weight: bold;
}}
QLineEdit, QComboBox, QSpinBox, QTabWidget::pane {{
    background-color: {c['bg_entry']};
    color: {c['fg_entry']};
    border: 1px solid {c['scrollbar']};
    border-radius: 6px;
    padding: 4px 8px;
}}
QTabWidget::pane {{
    background-color: {c['bg_main']};
    border-top: 2px solid {c['select_bg']};
}}
QTabBar::tab {{
    background-color: {c['btn_bg']};
    color: {c['btn_fg_active']};
    padding: 7px 16px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}}
QTabBar::tab:selected {{
    background-color: {c['select_bg']};
    color: #ffffff;
}}
QTableWidget {{
    background-color: {c['bg_text']};
    color: {c['fg_text']};
    gridline-color: {c['scrollbar']};
    border: none;
}}
QTableWidget::item:selected {{
    background-color: {c['select_bg']};
    color: #ffffff;
}}
QHeaderView {{
    background-color: {c['btn_bg']};
    border: none;
}}
QHeaderView::section {{
    background-color: {c['btn_bg']};
    color: {c['btn_fg_active']};
    border: none;
    padding: 5px;
}}
QRadioButton, QCheckBox {{
    color: {c['fg_main']};
    background-color: transparent;
    spacing: 6px;
}}
QListWidget {{
    background-color: {c['sidebar_bg']};
    color: {c['fg_text']};
    border: none;
}}
QListWidget::item:selected {{
    background-color: {c['select_bg']};
    color: #ffffff;
}}
QTextEdit, QPlainTextEdit {{
    background-color: {c['bg_text']};
    color: {c['fg_text']};
    border: none;
}}
QGroupBox {{
    color: {c['fg_main']};
    border: 1px solid {c['scrollbar']};
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 10px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}}
QScrollBar:vertical {{
    background: {c['bg_main']};
    width: 12px;
    border: none;
}}
QScrollBar::handle:vertical {{
    background: {c['scroll_thumb']};
    border-radius: 6px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{
    background: {c['scroll_active']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QStatusBar {{
    background-color: {c['bg_main']};
    color: {c['fg_main']};
}}
"""
