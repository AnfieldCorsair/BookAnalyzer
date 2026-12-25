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


def _run_search(main_window, folder, query="сигнал"):
    window = main_window.open_folder_search()
    window.set_folder(folder)
    window.query_edit.setText(query)
    result = window.run_search()
    assert result is not None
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


def test_folder_search_groups_files_counts_and_errors(main_window, tmp_path):
    folder = _folder(tmp_path)
    window, result = _run_search(main_window, folder)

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
    flat = window.run_search()
    assert flat is not None and flat.total_matches == 7
    assert "inner.txt" not in {_basename(p) for p in flat.file_counts}


def test_folder_search_validation(main_window, tmp_path):
    window = main_window.open_folder_search()
    window.set_folder(tmp_path)
    window.query_edit.setText("   ")
    assert window.run_search() is None
    assert "запрос" in window.summary_label.text().casefold()
    window.query_edit.setText("сигнал")
    window.set_folder(tmp_path / "missing")
    assert window.run_search() is None
    assert "недоступна" in window.summary_label.text()


def test_open_md_hit_in_reader(main_window, tmp_path):
    folder = _folder(tmp_path)
    window, _result = _run_search(main_window, folder)
    _click_hit(window, "b.md")

    reader = main_window._reader_window
    assert reader is not None
    assert reader.search_edit.text() == "сигнал"
    assert reader.chapters[0].title == "Глава окна"
    assert reader.text_area.textCursor().selectedText().casefold() == "сигнал"
    assert _record_for(main_window, "b.md").format == "md"


def test_open_docx_and_epub_hits_in_reader(main_window, tmp_path):
    folder = _folder(tmp_path)
    window, _result = _run_search(main_window, folder)

    _click_hit(window, "d.docx")
    reader = main_window._reader_window
    assert reader is not None
    assert reader.text_area.textCursor().selectedText().casefold() == "сигнал"
    assert _record_for(main_window, "d.docx").format == "docx"

    window, _result = _run_search(main_window, folder)
    _click_hit(window, "book.epub")
    reader = main_window._reader_window
    assert reader is not None
    assert [c.title for c in reader.chapters] == ["Глава первая"]
    assert reader.text_area.textCursor().selectedText().casefold() == "сигнал"
    assert _record_for(main_window, "book.epub").format == "epub"
