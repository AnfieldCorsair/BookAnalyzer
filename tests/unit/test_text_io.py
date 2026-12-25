"""Декодирование книг: UTF-8 с fallback на CP1251."""

from book_analyzer.core import decode_book_bytes, read_book


def test_decode_utf8():
    assert decode_book_bytes("Привет, мир!".encode()) == "Привет, мир!"


def test_decode_cp1251_fallback():
    raw = "Привет, мир!".encode("cp1251")
    assert decode_book_bytes(raw) == "Привет, мир!"


def test_decode_strips_utf8_bom():
    # Регрессия cleanup: BOM оставлял \ufeff, и «Глава 1» на первой
    # строке могла не распознаться как заголовок.
    raw = b"\xef\xbb\xbf" + "Глава 1\nТекст".encode()
    assert decode_book_bytes(raw) == "Глава 1\nТекст"


def test_read_book(tmp_path):
    path = tmp_path / "book.txt"
    path.write_bytes("Глава 1\nТекст".encode("cp1251"))
    assert read_book(path) == "Глава 1\nТекст"


PROSE = (
    "Глава 1\n"
    "Он сказал, что не придёт, и она осталась одна. Мы были в то время "
    "у реки, и он смотрел на воду, как будто думал о чём-то своём. "
    '"Ты придёшь?" - спросил он. "Приду", - ответила она и улыбнулась. '
    "Это было давно, но он помнил всё, как будто вчера.\n"
    "Глава 2\n"
    "На следующий день он пришёл снова, и она уже ждала его у реки."
)


def test_detect_and_decode_legacy_encodings():
    from book_analyzer.core import detect_encoding

    for encoding in ("cp1251", "koi8-r", "cp866"):
        raw = PROSE.encode(encoding)
        assert detect_encoding(raw) == encoding
        assert decode_book_bytes(raw) == PROSE


def test_detect_utf16_with_and_without_bom():
    from book_analyzer.core import detect_encoding

    raw_bom = PROSE.encode("utf-16")  # с BOM
    assert detect_encoding(raw_bom) == "utf-16"
    assert decode_book_bytes(raw_bom) == PROSE

    raw_le = PROSE.encode("utf-16-le")  # без BOM — эвристика нулей
    assert detect_encoding(raw_le) == "utf-16-le"
    assert decode_book_bytes(raw_le) == PROSE


def test_detect_utf8_and_ascii_stay_utf8():
    from book_analyzer.core import detect_encoding

    assert detect_encoding(PROSE.encode("utf-8")) == "utf-8"
    assert detect_encoding(b"Plain ASCII text.\nChapter 1\n") == "utf-8"


# --- book_id: чанки + кэш по (путь, размер, mtime) ---------------------------


def test_book_id_for_path_chunked_matches_bytes(tmp_path):
    import hashlib

    from book_analyzer.core import book_id_for_bytes, book_id_for_path

    data = (b"0123456789abcdef" * 200_000)  # ~3.2 МБ — несколько чанков
    path = tmp_path / "big.bin"
    path.write_bytes(data)
    assert book_id_for_path(path) == hashlib.sha256(data).hexdigest()
    assert book_id_for_path(path) == book_id_for_bytes(data)


def test_book_id_cache_uses_size_and_mtime(tmp_path):
    import os

    from book_analyzer.core import book_id_for_path
    from book_analyzer.core.text_io import _book_id_cache

    _book_id_cache.clear()
    path = tmp_path / "book.txt"
    path.write_bytes(b"aaaa")
    first = book_id_for_path(path)
    stat = path.stat()
    assert first
    # Тот же размер и mtime — кэш отдаёт значение без перечитывания,
    # даже если байты на диске уже другие (ключ кэша = size+mtime).
    path.write_bytes(b"bbbb")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert book_id_for_path(path) == first
    # Новый mtime — пересчёт.
    os.utime(
        path,
        ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000),
    )
    assert book_id_for_path(path) != first
    _book_id_cache.clear()


def test_book_id_for_missing_path_is_empty(tmp_path):
    from book_analyzer.core import book_id_for_path

    assert book_id_for_path(tmp_path / "nope.txt") == ""
