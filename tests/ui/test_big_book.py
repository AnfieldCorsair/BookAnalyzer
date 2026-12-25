"""Большие книги: непрерывная лента, разметка и переходы по заметкам.

Регрессия на аудит 5 МБ .txt: межстрочный интервал применялся циклом по
всем блокам документа (в видимом документе это квадратичная инвалидация
раскладки — лента строилась ~100 с), а заголовки ленты искались по тексту
блоков, из-за чего строка тела, равная заголовку следующей главы, уводила
границу сегмента.
"""

from PySide6.QtGui import QTextCursor

from book_analyzer.core.models import Chapter
from book_analyzer.ui.reader_window import ReaderWindow


def _big_chapters(chapters: int = 12, paras: int = 150) -> list[Chapter]:
    result = []
    for ch in range(1, chapters + 1):
        body = "\n".join(
            f"Абзац {i} главы {ch}: Химик сказал сигнал громко и ушёл думать."
            for i in range(paras)
        )
        result.append(Chapter(title=f"Глава {ch}", content=body))
    return result


def test_continuous_build_formats_whole_document(qtbot, config):
    reader = ReaderWindow(None, "", config, None, chapters=_big_chapters())
    qtbot.addWidget(reader)
    reader.show()

    reader.continuous_mode_button.click()

    document = reader.text_area.document()
    assert reader.reading_mode == "continuous"
    assert document.blockCount() > 1500
    # Интервал выставлен на всём документе, включая последний блок.
    assert document.firstBlock().blockFormat().lineHeight() == 120.0
    assert document.lastBlock().blockFormat().lineHeight() == 120.0
    assert len(reader._heading_blocks) == 12
    for index, block_number in enumerate(reader._heading_blocks):
        block = document.findBlockByNumber(block_number)
        assert block.text() == f"Глава {index + 1}"


def test_continuous_heading_offsets_ignore_title_like_body_line(qtbot, config):
    chapters = [
        Chapter(
            title="Глава 1",
            content="Начало.\nГлава 2\nЕщё текст первой главы.",
        ),
        Chapter(title="Глава 2", content="Текст второй главы."),
    ]
    reader = ReaderWindow(None, "", config, None, chapters=chapters)
    qtbot.addWidget(reader)
    reader.show()
    reader.continuous_mode_button.click()

    document = reader.text_area.document()
    title_blocks = [
        block.blockNumber()
        for block in iter_blocks(document)
        if block.text() == "Глава 2"
    ]
    assert len(title_blocks) == 2  # строка тела + настоящий заголовок
    fake_block, real_heading = title_blocks
    assert reader._heading_blocks[1] == real_heading
    assert reader._chapter_at_block(fake_block) == 0
    assert reader._chapter_at_block(real_heading) == 1


def iter_blocks(document):
    block = document.begin()
    while block.isValid():
        yield block
        block = block.next()


def test_big_chapter_annotation_at_end_jumps_exactly(qtbot, config, tmp_path):
    book_path = tmp_path / "big.txt"
    chapters = _big_chapters(chapters=3, paras=400)
    text = "\n\n".join(f"{c.title}\n{c.content}" for c in chapters)
    book_path.write_text(text, encoding="utf-8")
    reader = ReaderWindow(None, text, config, str(book_path))
    qtbot.addWidget(reader)
    reader.show()

    reader.load_chapter(1)
    needle = "Абзац 399 главы 2"
    start = reader.chapters[1].content.index(needle)
    header = len(reader.chapters[1].title) + 2
    cursor = QTextCursor(reader.text_area.document())
    cursor.setPosition(header + start)
    cursor.setPosition(header + start + len(needle), QTextCursor.KeepAnchor)
    reader.text_area.setTextCursor(cursor)
    annotation = reader.create_annotation_from_selection()
    assert annotation is not None
    assert annotation.chapter_index == 1

    reader.load_chapter(0)
    assert reader.jump_to_annotation(annotation.id) is True
    assert reader.current_chapter_index == 1
    assert reader.text_area.textCursor().selectedText() == needle
