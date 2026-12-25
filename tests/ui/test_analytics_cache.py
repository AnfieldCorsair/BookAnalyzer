"""Кэш окон аналитики: ключ с keyword/версией алгоритма и LRU-лимит."""

from PySide6.QtWidgets import QWidget

from book_analyzer.core import ANALYSIS_ALGORITHM_VERSION
from book_analyzer.ui.main_window import MAX_CACHED_ANALYTICS


def test_analytics_cache_key_includes_keyword_and_algorithm(loaded_window, config):
    key = loaded_window._analytics_book_key()
    # #19: ключ несёт tuple(keywords) + режим/шаблон оглавления + версию алгоритма.
    assert key[-4:] == (
        tuple(config.get_keywords()),
        str(config.get("toc_mode") or "auto"),
        str(config.get("toc_regex") or ""),
        ANALYSIS_ALGORITHM_VERSION,
    )

    before = loaded_window._analytics_book_key()
    config.set_keywords(["часть"])
    after = loaded_window._analytics_book_key()
    assert before != after  # смена keywords обязана инвалидировать кэш


def test_analytics_cache_evicts_least_recently_used(qtbot, loaded_window):
    windows = [QWidget() for _ in range(MAX_CACHED_ANALYTICS + 1)]
    for index, window in enumerate(windows):
        loaded_window._cache_analytics(("k", index), window)

    cache = loaded_window._analytics_cache
    assert len(cache) == MAX_CACHED_ANALYTICS
    assert ("k", 0) not in cache  # самый старый вытеснен

    # Повторное использование ключа двигает его в конец LRU.
    loaded_window._cache_analytics(("k", 1), windows[1])
    loaded_window._cache_analytics(("k", 99), QWidget())
    assert ("k", 1) in cache
    assert ("k", 2) not in cache
