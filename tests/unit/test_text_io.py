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
