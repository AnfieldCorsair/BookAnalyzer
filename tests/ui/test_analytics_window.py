"""«Лаборатория текста»: все шесть вкладок поверх core."""

from sample_data import SAMPLE_TEXT

from book_analyzer.core import (
    dialogue_balance,
    water_level,
    water_percentage,
)


def open_analytics(qtbot, loaded_window):
    window = loaded_window.open_analytics()
    assert window is not None
    qtbot.addWidget(window)
    # Бета: расчёт фоновый — дожидаемся готовности bundle (кэш окон не в счёт:
    # свежее окно здесь всегда новое).
    qtbot.waitUntil(lambda: window._bundle_state == "ready", timeout=10000)
    return window


def table_texts(table, column=0):
    return [table.item(row, column).text() for row in range(table.rowCount())]


def test_general_tab_matches_core(qtbot, loaded_window):
    window = open_analytics(qtbot, loaded_window)
    balance = dialogue_balance(SAMPLE_TEXT)
    assert window.author_label.text() == f"Авторский текст: {balance.author_percent:.1f}%"
    assert window.dialogue_label.text() == f"Диалоги: {balance.dialogue_percent:.1f}%"
    percent = water_percentage(SAMPLE_TEXT)
    assert window.water_label.text() == f"Процент стоп-слов: {percent:.1f}%"
    assert window.water_level_label.text() == water_level(percent)


def test_words_tab_top(qtbot, loaded_window):
    window = open_analytics(qtbot, loaded_window)
    window.tabs.setCurrentIndex(1)
    assert window.words_table.rowCount() > 0
    first = window.words_table.item(0, 0).text()
    assert first == "сигнал"  # 5 вхождений: топ тестовой книги


def test_sentences_tab_and_preview(qtbot, loaded_window):
    window = open_analytics(qtbot, loaded_window)
    window.tabs.setCurrentIndex(2)
    assert window.sentences_table.rowCount() > 0
    window.sentences_table.selectRow(0)
    assert window.sentence_preview.toPlainText()


def test_repetitions_tab(qtbot, loaded_window):
    window = open_analytics(qtbot, loaded_window)
    window.tabs.setCurrentIndex(3)
    words = table_texts(window.repetitions_table, column=1)
    assert "мама" in words


def test_heroes_tab_dynamic_columns(qtbot, loaded_window):
    window = open_analytics(qtbot, loaded_window)
    window.tabs.setCurrentIndex(4)
    assert window.heroes_table.columnCount() == 1  # до запуска анализа

    window.heroes_edit.setText("Химик, Сигнал")
    with qtbot.waitSignal(window.heroes_ready, timeout=5000):
        window.heroes_run_button.click()
    headers = [
        window.heroes_table.horizontalHeaderItem(i).text()
        for i in range(window.heroes_table.columnCount())
    ]
    assert headers == ["Глава", "Химик", "Сигнал"]
    assert window.heroes_table.rowCount() == len(
        [c for c in window._chapters]
    )
    # Глава 2: Химик×1, сигнал×3 (морфология по умолчанию: «Сигнала» + 2 голых).
    rows = {
        window.heroes_table.item(r, 0).text(): (
            window.heroes_table.item(r, 1).text(),
            window.heroes_table.item(r, 2).text(),
        )
        for r in range(window.heroes_table.rowCount())
    }
    assert rows["Глава 2"] == ("1", "3")


def test_heroes_exact_and_morphology_modes(qtbot, loaded_window):
    window = open_analytics(qtbot, loaded_window)
    window.tabs.setCurrentIndex(4)
    # По умолчанию — точное слово с морфологией.
    assert window.heroes_exact_box.isChecked()
    assert window.heroes_morpho_box.isChecked()

    window.heroes_edit.setText("Сигнал")
    with qtbot.waitSignal(window.heroes_ready, timeout=5000):
        window.heroes_run_button.click()

    def signal_count() -> str:
        for row in range(window.heroes_table.rowCount()):
            if window.heroes_table.item(row, 0).text() == "Глава 2":
                return window.heroes_table.item(row, 1).text()
        raise AssertionError("нет строки Главы 2")

    # «Сигнала не было, сигнал дважды сигнал»: морфология — 3, точное — 2.
    assert signal_count() == "3"
    # Обработчик сам пересчитает фоном — ждём heroes_ready на каждый тоггл.
    with qtbot.waitSignal(window.heroes_ready, timeout=5000):
        window.heroes_morpho_box.setChecked(False)
    assert signal_count() == "2"
    with qtbot.waitSignal(window.heroes_ready, timeout=5000):
        window.heroes_exact_box.setChecked(False)
    assert not window.heroes_morpho_box.isEnabled()
    assert signal_count() == "3"  # подстрока: снова 3, но уже вместе с «Сигнала»
    assert window._config.get("analytics_heroes_exact") is False
    assert window._config.get("analytics_heroes_morphology") is False


def test_proofread_tab_flags_double_space(qtbot, loaded_window):
    window = open_analytics(qtbot, loaded_window)
    window.tabs.setCurrentIndex(5)
    kinds = table_texts(window.proofread_table, column=0)
    assert "Двойной пробел" in kinds  # «пришёл,  чтобы» в тестовом тексте


def test_bundle_cancel_then_retry(qtbot, config):
    from book_analyzer.ui.analytics_window import AnalyticsWindow

    # Большой текст: bundle заведомо не мгновенный, отмена успевает сработать.
    window = AnalyticsWindow(None, SAMPLE_TEXT * 3000, config)
    qtbot.addWidget(window)
    assert window._bundle_state == "running"
    assert not window.cancel_button.isHidden()

    window.cancel_button.click()
    qtbot.waitUntil(lambda: window._bundle_state == "cancelled", timeout=20000)
    assert window.author_label.text().endswith("—")  # плейсхолдер цел
    assert window.cancel_button.text() == "Повторить"

    with qtbot.waitSignal(window.analysis_ready, timeout=30000):
        window.cancel_button.click()
    assert window._bundle_state == "ready"
    assert "Авторский текст:" in window.author_label.text()
    assert not window.author_label.text().endswith("—")
    window.shutdown_background_work()


def test_shutdown_background_work_stops_workers(qtbot, config):
    from book_analyzer.ui.analytics_window import AnalyticsWindow

    window = AnalyticsWindow(None, SAMPLE_TEXT * 800, config)
    qtbot.addWidget(window)
    window.shutdown_background_work()
    assert not window._bundle_worker.isRunning()
    assert not window._heroes_worker.isRunning()


def test_tables_capped_with_total_note(qtbot, config):
    # rc1-fix-2 (P0-5): сотни тысяч замечаний не вставляются в таблицу —
    # показываются первые ANALYTICS_ROW_LIMIT, итог — честный в подписи.
    from book_analyzer.ui.analytics_window import (
        ANALYTICS_ROW_LIMIT,
        AnalyticsWindow,
    )

    lines = ANALYTICS_ROW_LIMIT + 100
    text = "\n".join(f"строка{i}  слово{i} ещё{i}" for i in range(lines))
    window = AnalyticsWindow(None, text, config)
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: window._bundle_state == "ready", timeout=20000)

    window.tabs.setCurrentIndex(5)
    assert window.proofread_table.rowCount() == ANALYTICS_ROW_LIMIT
    note = window.proofread_note.text()
    assert f"из {lines:,}".replace(",", " ") in note
    # Повторов в этом тексте нет — подпись пуста, таблица пуста.
    assert window.repetitions_table.rowCount() == 0
    assert window.repetitions_note.text() == ""
