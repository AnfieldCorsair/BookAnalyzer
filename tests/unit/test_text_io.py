"""Декодирование книг: UTF-8 с fallback на CP1251."""

from book_analyzer.core import decode_book_bytes, read_book


def test_decode_utf8():
    assert decode_book_bytes("Привет, мир!".encode("utf-8")) == "Привет, мир!"


def test_decode_cp1251_fallback():
    raw = "Привет, мир!".encode("cp1251")
    assert decode_book_bytes(raw) == "Привет, мир!"


def test_read_book(tmp_path):
    path = tmp_path / "book.txt"
    path.write_bytes("Глава 1\nТекст".encode("cp1251"))
    assert read_book(path) == "Глава 1\nТекст"
