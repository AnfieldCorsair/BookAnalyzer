"""Глубокий поиск в читалке (C2): панель по главам, прыжок к месту, слово из аналитики."""

from PySide6.QtCore import Qt

from book_analyzer.core import BookSearchHit


def _open_reader(loaded_window):
    reader = loaded_window.open_reader()
    assert reader is not None
    return reader


def _hit_items(reader):
    return [
        reader.search_results_list.item(row)
        for row in range(reader.search_results_list.count())
        if isinstance(
            reader.search_results_list.item(row).data(Qt.ItemDataRole.UserRole),
            BookSearchHit,
        )
    ]


def test_global_search_groups_by_chapter_and_jumps(loaded_window):
    reader = _open_reader(loaded_window)
    reader.search_edit.setText("сигнал")
    hits = reader.run_global_search()

    # «Сигнал» в преамбуле + «Сигнала», «сигнал», «сигнал» в Главе 2 (подстрока).
    assert len(hits) == 4
    assert "4 совпадения" in reader.search_summary_label.text()
    assert "в 2 главах" in reader.search_summary_label.text()
    texts = [
        reader.search_results_list.item(row).text()
        for row in range(reader.search_results_list.count())
    ]
    headers = [t for t in texts if "совпад" in t]
    assert len(headers) == 2
    assert "Вступление" in headers[0] and "Глава 2" in headers[1]

    # Второе совпадение по книге — «Сигнала» в Главе 2: клик прыгает точно к нему.
    reader._on_search_result_clicked(_hit_items(reader)[1])
    assert reader.current_chapter_index == 2
    assert reader.text_area.textCursor().selectedText() == "Сигнал"  # подстрока в «Сигнала»


def test_global_search_whole_word_and_case_options(loaded_window):
    reader = _open_reader(loaded_window)
    reader.search_edit.setText("сигнал")

    reader.search_whole_word_box.setChecked(True)
    assert len(reader.run_global_search()) == 3  # «Сигнала» как слово не подходит

    reader.search_whole_word_box.setChecked(False)
    reader.search_case_box.setChecked(True)
    hits = reader.run_global_search()
    assert len(hits) == 2  # только строчные «сигнал» в Главе 2
    assert all(h.matched == "сигнал" for h in hits)


def test_apply_search_query_jumps_to_first_hit(loaded_window):
    reader = _open_reader(loaded_window)
    hits = reader.apply_search_query("сигнал", whole_word=True)
    assert len(hits) == 3
    assert reader.search_edit.text() == "сигнал"
    assert reader.current_chapter_index == 0  # первое совпадение — в преамбуле
    assert reader.text_area.textCursor().selectedText().casefold() == "сигнал"


def test_jump_to_hit_in_continuous_mode(loaded_window):
    reader = _open_reader(loaded_window)
    reader.continuous_mode_button.setChecked(True)
    hits = reader.apply_search_query("сигнал")
    chapter2_hit = next(h for h in hits if h.chapter_index == 2)
    assert reader.jump_to_search_hit(chapter2_hit) is True
    assert reader.text_area.textCursor().selectedText() == "Сигнал"  # подстрока в «Сигнала»


def test_analytics_word_single_click_opens_reader_search(qtbot, loaded_window):
    analytics = loaded_window.open_analytics()
    assert analytics is not None
    qtbot.addWidget(analytics)
    qtbot.waitUntil(lambda: analytics._bundle_state == "ready", timeout=10000)
    analytics.tabs.setCurrentIndex(1)
    first = analytics.words_table.item(0, 0)
    assert first is not None and first.text() == "сигнал"

    analytics.words_table.itemClicked.emit(first)  # #22: одиночный клик

    reader = loaded_window._reader_window
    assert reader is not None
    assert reader.search_edit.text() == "сигнал"
    assert len(reader._search_hits) == 3  # поиск целиком словом, без регистра
    assert reader.text_area.textCursor().selectedText().casefold() == "сигнал"


# --- #22: точная форма слова, постраничный показ, память по книге -------------


def test_analytics_word_exact_form_setting(qtbot, loaded_window, config):
    analytics = loaded_window.open_analytics()
    assert analytics is not None
    qtbot.addWidget(analytics)
    qtbot.waitUntil(lambda: analytics._bundle_state == "ready", timeout=10000)
    analytics.tabs.setCurrentIndex(1)
    first = analytics.words_table.item(0, 0)
    assert first is not None and first.text() == "сигнал"
    assert analytics.exact_word_box.isChecked()  # по умолчанию — точная форма

    # Сброс галочки: поиск подстрокой находит и словоформы («сигнала» и т.п.).
    analytics.exact_word_box.setChecked(False)
    assert config.get("analytics_word_exact") is False
    analytics.words_table.itemClicked.emit(first)
    reader = loaded_window._reader_window
    assert reader is not None
    assert len(reader._search_hits) > 3  # больше, чем точных 3 из соседнего теста

    # Настройка переживает новый экземпляр аналитики.
    analytics2 = loaded_window.open_analytics()
    assert analytics2 is not None
    assert analytics2.exact_word_box.isChecked() is False


def test_reader_search_paging_with_exact_counter(qtbot, main_window, tmp_path):
    text = "Глава 1\n" + "слово сигнал здесь.\n" * 250
    book = tmp_path / "many.txt"
    book.write_text(text, encoding="utf-8")
    assert main_window.load_book(book) is True
    reader = main_window.open_reader()
    assert reader is not None
    qtbot.addWidget(reader)

    hits = reader.run_global_search("сигнал")
    assert len(hits) == reader.SEARCH_PAGE_SIZE
    assert reader._search_total == 250
    assert "250" in reader.search_summary_label.text()
    assert "показано 200" in reader.search_summary_label.text()
    assert reader.search_more_button.isVisible() or not reader.search_more_button.isHidden()

    reader.search_more_button.click()
    assert reader._search_shown == 250
    assert len(reader._search_hits) == 250
    assert "показано" not in reader.search_summary_label.text()
    assert reader.search_results_list.count() > 200  # заголовок + строки страницы


def test_reader_search_memory_per_book_and_clear(qtbot, config, tmp_path):
    from book_analyzer.ui.reader_window import ReaderWindow

    book_a = tmp_path / "a.txt"
    book_a.write_text("Глава 1\nальфа бета\n", encoding="utf-8")
    book_b = tmp_path / "b.txt"
    book_b.write_text("Глава 1\nгамма дельта\n", encoding="utf-8")

    def open_reader(path, text):
        reader = ReaderWindow(None, text, config, str(path))
        qtbot.addWidget(reader)
        reader.show()
        return reader

    reader_a = open_reader(book_a, book_a.read_text(encoding="utf-8"))
    reader_a.search_edit.setText("альфа")
    reader_a.run_global_search()
    reader_b = open_reader(book_b, book_b.read_text(encoding="utf-8"))
    reader_b.search_edit.setText("гамма")
    reader_b.run_global_search()

    # Каждая книга вспоминает свой запрос, а не последний глобальный.
    reader_a2 = open_reader(book_a, book_a.read_text(encoding="utf-8"))
    assert reader_a2.search_edit.text() == "альфа"
    reader_b2 = open_reader(book_b, book_b.read_text(encoding="utf-8"))
    assert reader_b2.search_edit.text() == "гамма"

    # Кнопка «Очистить» забывает запрос этой книги.
    reader_a2.search_clear_button.click()
    assert reader_a2.search_edit.text() == ""
    reader_a3 = open_reader(book_a, book_a.read_text(encoding="utf-8"))
    assert reader_a3.search_edit.text() == ""
    # У другой книги память не тронута.
    reader_b3 = open_reader(book_b, book_b.read_text(encoding="utf-8"))
    assert reader_b3.search_edit.text() == "гамма"


def test_search_pages_reuse_spans_without_recompute(qtbot, config, monkeypatch):
    # P0-6: спаны глав считаются один раз на первой странице; догрузка
    # страниц не пересчитывает их (раньше каждая страница платила полный
    # подстрочный проход по книге).
    import book_analyzer.ui.reader_window as reader_module
    from book_analyzer.ui.reader_window import ReaderWindow

    text = "\n".join(f"Глава {i}\nальфа бета" for i in range(1, 8))
    calls = []
    real_spans = reader_module.chapter_spans

    def counting_spans(*args, **kwargs):
        calls.append(1)
        return real_spans(*args, **kwargs)

    monkeypatch.setattr(reader_module, "chapter_spans", counting_spans)
    monkeypatch.setattr(ReaderWindow, "SEARCH_PAGE_SIZE", 3)

    book = config.path.parent / "big.txt"
    book.write_text(text, encoding="utf-8")
    reader = ReaderWindow(None, text, config, str(book))
    qtbot.addWidget(reader)
    reader.show()
    reader.search_edit.setText("альфа")

    first = reader.run_global_search()
    assert reader._search_total == 7
    assert reader._search_shown == 3
    spans_after_first = len(calls)

    reader._load_next_search_page()
    reader._load_next_search_page()
    assert reader._search_shown == 7
    assert len(reader._search_hits) == 7
    assert first[0].chapter_index is not None
    assert len(calls) == spans_after_first  # страницы 2+ спаны не пересчитывают
