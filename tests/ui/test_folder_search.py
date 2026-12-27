"""Поиск по папке (C3): окно, группировка по файлам, открытие файла на совпадении."""

import zipfile
from io import BytesIO
from xml.sax.saxutils import escape

from epub_sample import make_epub_bytes, xhtml
from fb2_sample import make_fb2_bytes
from PySide6.QtCore import Qt


def _docx_bytes(paragraphs: list[str]) -> bytes:
    body = "".join(
        f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in paragraphs
    )
    xml = (
        '<?xml version="1.0"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


def _folder(tmp_path):
    (tmp_path / "a.txt").write_text(
        "Глава 1\nСигнал звучал громко.\nГлава 2\nТишина и снова сигнал.\n",
        encoding="utf-8",
    )
    (tmp_path / "b.md").write_text("# Глава окна\nсигнал строка\n", encoding="utf-8")
    (tmp_path / "d.docx").write_bytes(_docx_bytes(["сигнал в docx"]))
    (tmp_path / "book.epub").write_bytes(
        make_epub_bytes({"ch1.xhtml": xhtml("<h1>Глава первая</h1><p>сигнал в epub</p>")})
    )
    (tmp_path / "book.fb2").write_bytes(make_fb2_bytes())
    (tmp_path / "junk.txt").write_bytes("сигнал".encode() + b"\x00bin")
    nested = tmp_path / "sub"
    nested.mkdir()
    (nested / "inner.txt").write_text("глубокий сигнал\n", encoding="utf-8")
    return tmp_path


def _wait_search(qtbot, window):
    """Запустить фоновый поиск (#23) и дождаться итогового сигнала."""
    with qtbot.waitSignal(window.search_finished, timeout=15000) as blocker:
        assert window.run_search() is True
    return blocker.args[0]


def _run_search(qtbot, main_window, folder, query="сигнал"):
    window = main_window.open_folder_search()
    window.set_folder(folder)
    window.query_edit.setText(query)
    result = _wait_search(qtbot, window)
    return window, result


def _basename(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _click_hit(window, filename: str) -> None:
    for row in range(window.results_list.count()):
        item = window.results_list.item(row)
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and _basename(data[0]) == filename:
            window._on_item_clicked(item)
            return
    raise AssertionError(f"совпадение для {filename} не найдено в результатах")


def _record_for(main_window, filename: str):
    return next(r for r in main_window.library_books() if _basename(r.path) == filename)


def test_folder_search_groups_files_counts_and_errors(qtbot, main_window, tmp_path):
    folder = _folder(tmp_path)
    window, result = _run_search(qtbot, main_window, folder)

    counts = {_basename(p): c for p, c in result.file_counts.items()}
    assert counts == {
        "a.txt": 2,
        "b.md": 1,
        "d.docx": 1,
        "book.epub": 1,
        "book.fb2": 2,
        "inner.txt": 1,
    }
    assert "Совпадений: 8" in window.summary_label.text()
    assert "junk.txt" in window.errors_edit.toPlainText()

    headers = [
        window.results_list.item(row).text()
        for row in range(window.results_list.count())
        if window.results_list.item(row).data(Qt.ItemDataRole.UserRole) is None
    ]
    assert any(h.startswith("b.md") and "md" in h for h in headers)
    assert any(h.startswith("a.txt") for h in headers)

    window.recursive_box.setChecked(False)
    flat = _wait_search(qtbot, window)
    assert flat.total_matches == 7
    assert "inner.txt" not in {_basename(p) for p in flat.file_counts}


def test_folder_search_validation(main_window, tmp_path):
    window = main_window.open_folder_search()
    window.set_folder(tmp_path)
    window.query_edit.setText("   ")
    assert window.run_search() is False
    assert "запрос" in window.summary_label.text().casefold()
    window.query_edit.setText("сигнал")
    window.set_folder(tmp_path / "missing")
    assert window.run_search() is False
    assert "недоступна" in window.summary_label.text()


def test_open_md_hit_in_reader(qtbot, main_window, tmp_path):
    folder = _folder(tmp_path)
    window, _result = _run_search(qtbot, main_window, folder)
    _click_hit(window, "b.md")

    reader = main_window._reader_window
    assert reader is not None
    assert reader.search_edit.text() == "сигнал"
    assert reader.chapters[0].title == "Глава окна"
    assert reader.text_area.textCursor().selectedText().casefold() == "сигнал"
    assert _record_for(main_window, "b.md").format == "md"


def test_open_docx_and_epub_hits_in_reader(qtbot, main_window, tmp_path):
    folder = _folder(tmp_path)
    window, _result = _run_search(qtbot, main_window, folder)

    _click_hit(window, "d.docx")
    reader = main_window._reader_window
    assert reader is not None
    assert reader.text_area.textCursor().selectedText().casefold() == "сигнал"
    assert _record_for(main_window, "d.docx").format == "docx"

    window, _result = _run_search(qtbot, main_window, folder)
    _click_hit(window, "book.epub")
    reader = main_window._reader_window
    assert reader is not None
    assert [c.title for c in reader.chapters] == ["Глава первая"]
    assert reader.text_area.textCursor().selectedText().casefold() == "сигнал"
    assert _record_for(main_window, "book.epub").format == "epub"


def test_folder_search_cancel_keeps_partial_results(qtbot, main_window, tmp_path):
    """Отмена фонового поиска: сигнал приходит с cancelled, UI разблокирован."""
    folder = tmp_path / "many"
    folder.mkdir()
    for index in range(30):
        (folder / f"f{index:02d}.txt").write_text(
            "сигнал в файле\n", encoding="utf-8"
        )
    window = main_window.open_folder_search()
    window.set_folder(folder)
    window.query_edit.setText("сигнал")
    with qtbot.waitSignal(window.search_finished, timeout=15000) as blocker:
        assert window.run_search() is True
        window.cancel_button.click() if window.cancel_button.isVisible() else None
    result = blocker.args[0]
    # Либо поиск успел раньше клика, либо отменён — в любом случае итог честный.
    assert result.total_matches == len(result.hits) or result.cancelled
    assert not window.cancel_button.isVisible()
    assert window.run_button.isEnabled()
    # Повторный поиск после отмены работает.
    result2 = _wait_search(qtbot, window)
    assert result2.total_matches == 30


def test_folder_search_file_limit_spin_persists(qtbot, main_window, config):
    window = main_window.open_folder_search()
    window.file_limit_spin.setValue(7)
    assert config.get("folder_search_file_limit_mb") == 7
    window2 = main_window.open_folder_search()
    assert window2.file_limit_spin.value() == 7


def test_search_worker_failure_emits_failed_not_hang(qtbot, tmp_path, monkeypatch):
    # rc1-fix-4 (P1-7): исключение движка в воркере — сигнал failed,
    # поток завершается, окно показывает ошибку вместо вечного «Отмена…».
    import book_analyzer.ui.folder_search_window as search_module
    from book_analyzer.ui.folder_search_window import _FolderSearchWorker

    def exploding_stream(**kwargs):
        raise RuntimeError("движок упал")

    monkeypatch.setattr(search_module, "search_folder_stream", exploding_stream)
    worker = _FolderSearchWorker({"folder": str(tmp_path), "query": "сигнал"})
    with qtbot.waitSignal(worker.failed, timeout=5000) as blocker:
        worker.start()
    assert "движок упал" in blocker.args[0]
    assert worker.wait(5000)


def test_folder_search_window_shows_worker_failure(qtbot, main_window, tmp_path, monkeypatch):
    import book_analyzer.ui.folder_search_window as search_module

    def exploding_stream(**kwargs):
        raise RuntimeError("движок упал")

    monkeypatch.setattr(search_module, "search_folder_stream", exploding_stream)
    _folder(tmp_path)
    window = main_window.open_folder_search()
    window.set_folder(tmp_path)
    window.query_edit.setText("сигнал")
    assert window.run_search() is True
    qtbot.waitUntil(
        lambda: "Ошибка поиска" in window.summary_label.text(), timeout=5000
    )
    assert window.run_button.isEnabled()
