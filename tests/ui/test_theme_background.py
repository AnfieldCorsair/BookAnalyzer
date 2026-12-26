"""Корни страниц обязаны попадать под правило фона темы (bg_main).

Регрессия релизного аудита a7: ``FolderSearchWindow`` и
``ReadingStatsWindow`` не имели objectName и не были в селекторе фона —
на тёмной теме верх страниц рисовался светлой системной палитрой, подписи
были почти не видны (видно на старых кадрах галереи).
"""

from book_analyzer.ui.folder_search_window import FolderSearchWindow
from book_analyzer.ui.reading_stats_window import ReadingStatsWindow
from book_analyzer.ui.theme import get_stylesheet

# Корни всех страниц главного окна (стек страниц): домашняя, читалка,
# «Лаборатория текста», поиск по папке, статистика чтения.
PAGE_ROOT_NAMES = (
    "homePage",
    "readerWindow",
    "analyticsWindow",
    "folderSearchPage",
    "readingStatsPage",
)


def test_all_page_roots_listed_in_theme_background_rule():
    css = get_stylesheet("Dark")
    for name in PAGE_ROOT_NAMES:
        assert f"#{name}" in css, name


def test_folder_and_stats_pages_carry_the_expected_object_names(qtbot):
    css = get_stylesheet("Dark")
    for page, expected in (
        (FolderSearchWindow(), "folderSearchPage"),
        (ReadingStatsWindow(), "readingStatsPage"),
    ):
        assert page.objectName() == expected
        assert f"#{expected}" in css
        page.deleteLater()
