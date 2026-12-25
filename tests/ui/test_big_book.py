"""Большие книги: непрерывная лента, разметка и переходы по заметкам.

Регрессия на аудит 5 МБ .txt: межстрочный интервал применялся циклом по
всем блокам документа (в видимом документе это квадратичная инвалидация
раскладки — лента строилась ~100 с), а заголовки ленты искались по тексту
блоков, из-за чего строка тела, равная заголовку следующей главы, уводила
границу сегмента.

Полировка #15: лента ленивая (заголовки + заглушки, текст по мере
чтения) — здесь же бенчмарки-пороги на 20 МБ txt и EPUB-1000.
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


def test_continuous_build_is_lazy_then_materializes_on_jump(qtbot, config):
    # Ленивая лента (полировка #15): при построении в документе только
    # заголовки и заглушки тел; настоящие абзацы появляются при подгрузке.
    reader = ReaderWindow(None, "", config, None, chapters=_big_chapters())
    qtbot.addWidget(reader)
    reader.show()

    reader.continuous_mode_button.click()

    document = reader.text_area.document()
    assert reader.reading_mode == "continuous"
    # Стартовая порция — окрестность главы 0; вся книга в документ не влезла.
    assert reader._loaded_chapters == {0, 1}
    assert "Абзац 0 главы 12" not in document.toPlainText()
    # Интервал выставлен и на заглушках, включая последний блок.
    assert document.firstBlock().blockFormat().lineHeight() == 120.0
    assert document.lastBlock().blockFormat().lineHeight() == 120.0
    assert len(reader._heading_blocks) == 12
    for index, block_number in enumerate(reader._heading_blocks):
        block = document.findBlockByNumber(block_number)
        assert block.text() == f"Глава {index + 1}"

    # Прыжок в последнюю главу подгружает её текст и форматирует блоки.
    reader.load_chapter(11)
    assert 11 in reader._loaded_chapters
    plain = document.toPlainText()
    assert "Абзац 0 главы 12" in plain
    assert document.lastBlock().blockFormat().lineHeight() == 120.0
    # Границы сегментов после подгрузки не уехали.
    assert len(reader._heading_blocks) == 12
    for index, block_number in enumerate(reader._heading_blocks):
        block = document.findBlockByNumber(block_number)
        assert block.text() == f"Глава {index + 1}"


def test_continuous_scroll_materializes_visible_chapters(qtbot, config):
    reader = ReaderWindow(None, "", config, None, chapters=_big_chapters())
    qtbot.addWidget(reader)
    reader.show()
    reader.continuous_mode_button.click()

    bar = reader.text_area.verticalScrollBar()
    bar.setValue(bar.maximum())
    qtbot.wait(50)

    # Скролл вниз подгрузил конец книги без явного load_chapter.
    assert 11 in reader._loaded_chapters
    assert "Абзац 149 главы 12" in reader.text_area.document().toPlainText()
    assert reader.current_chapter_index >= 10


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


def test_continuous_search_jump_with_empty_and_duplicate_headings(qtbot, config):
    # Полировка #15: поиск по офсетам сегментов не путает пустые главы
    # и одинаковые заголовки подряд — прыжок попадает в свою главу.
    chapters = [
        Chapter(title="Глава 1", content="альфа первая"),
        Chapter(title="Глава 1", content=""),
        Chapter(title="Глава 1", content="уникальный хвост"),
        Chapter(title="Глава 2", content="альфа финал"),
    ]
    text = "\n\n\n".join(f"{c.title}\n\n{c.content}" for c in chapters)
    reader = ReaderWindow(None, text, config, None, chapters=chapters)
    qtbot.addWidget(reader)
    reader.show()
    reader.continuous_mode_button.click()

    hits = reader.run_global_search("уникальный")
    assert len(hits) == 1 and hits[0].chapter_index == 2
    assert reader.jump_to_search_hit(hits[0]) is True
    assert reader.current_chapter_index == 2
    assert "уникальный" in reader.text_area.textCursor().selectedText()

    hits = reader.run_global_search("альфа")
    assert [h.chapter_index for h in hits] == [0, 3]
    assert reader.jump_to_search_hit(hits[1]) is True
    assert reader.current_chapter_index == 3
    assert "альфа" in reader.text_area.textCursor().selectedText()

    assert reader.jump_to_search_hit(hits[0]) is True
    assert reader.current_chapter_index == 0


def test_continuous_lazy_build_20mb_txt_is_fast(qtbot, config, tmp_path):
    # Бенчмарк #15/#17: лента 20 МБ txt строится из заголовков и заглушек;
    # порог щедрый (CI медленнее), но целиком в документ книга не ложится.
    from time import perf_counter

    para = "Химик сказал сигнал громко и ушёл думать о жизни в дальнем углу комнаты.\n"
    body = para * 140
    text = "".join(f"Глава {i}\n{body}" for i in range(1, 2001))
    assert len(text) > 19_000_000
    book = tmp_path / "big.txt"
    book.write_text(text, encoding="utf-8")

    reader = ReaderWindow(None, text, config, str(book))
    qtbot.addWidget(reader)
    reader.show()

    started = perf_counter()
    reader.continuous_mode_button.click()
    build_elapsed = perf_counter() - started
    # Порог CI-регрессии #17: целиком собранная лента строилась ~12 с;
    # ленивая — доли секунды локально, порог с запасом под медленные раннеры.
    assert build_elapsed < 3.0, f"лента 20 МБ строилась {build_elapsed:.2f} с (порог 3 с)"

    document = reader.text_area.document()
    assert document.characterCount() < 1_000_000  # не вся книга в документе
    assert reader._loaded_chapters == {0, 1}

    started = perf_counter()
    reader.load_chapter(1999)
    jump_elapsed = perf_counter() - started
    assert jump_elapsed < 5.0
    assert "Химик сказал сигнал" in document.toPlainText()


def test_continuous_epub_1000_spine_docs_is_fast(qtbot, main_window, tmp_path):
    # Бенчмарк #15: EPUB с тысячей spine-документов открывается лениво;
    # оглавление при этом сворачивается в группы (≤50 строк).
    from time import perf_counter

    from epub_sample import make_epub_bytes, xhtml

    documents = {
        f"ch{i}.xhtml": xhtml(f"<h1>Глава {i}</h1><p>Текст {i} про сигналы.</p>")
        for i in range(1000)
    }
    book = tmp_path / "many.epub"
    book.write_bytes(make_epub_bytes(documents))
    assert main_window.load_book(book) is True

    reader = main_window.open_reader()
    assert reader is not None
    qtbot.addWidget(reader)
    reader.show()
    assert len(reader.chapters) == 1000
    assert reader.chapter_list.count() <= 50

    started = perf_counter()
    reader.continuous_mode_button.click()
    assert perf_counter() - started < 5.0
    assert reader.text_area.document().characterCount() < 100_000

    reader.load_chapter(999)
    assert "Текст 999 про сигналы" in reader.text_area.document().toPlainText()
