"""Hardening (бета): корпус битых/враждебных файлов -> только типизированная ошибка.

Раньше каждый такой случай мог утечь необработанным исключением низшего
уровня: ``UnicodeDecodeError`` центрального каталога ZIP,
``NotImplementedError`` неподдерживаемого сжатия, ``zlib.error`` битого
deflate, ``BadZipFile`` по CRC, ``RecursionError`` на патологически
глубокой вложенности XML. Контракт парсеров: документ или
``ExtractError``/``EpubError``/``Fb2Error`` — никогда иное исключение.
"""

import io
import struct
import zipfile

import pytest

from book_analyzer.core import ExtractError, extract_document
from book_analyzer.core.epub import EpubError, extract_cover, parse_epub
from book_analyzer.core.fb2 import Fb2Error, parse_fb2

CONTAINER = (
    b'<?xml version="1.0"?>'
    b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    b'<rootfiles><rootfile full-path="c.opf"/></rootfiles></container>'
)
OPF = (
    b'<?xml version="1.0"?>'
    b'<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
    b'<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
    b"</manifest><spine><itemref idref=\"c1\"/></spine></package>"
)
CHAPTER = b"<html><body><p>" + b"word " * 2000 + b"</p></body></html>"


def _zip(members, compression=zipfile.ZIP_DEFLATED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _flip(data, start, count=40):
    """Инвертировать байты с позиции — порча сжатых данных посередине архива."""
    mutated = bytearray(data)
    for index in range(start, min(start + count, len(mutated))):
        mutated[index] ^= 0xFF
    return bytes(mutated)


def _unsupported_compression(data):
    """Метод сжатия 99 (несуществующий) в локальных и центральных заголовках."""
    raw = bytearray(data)
    position = 0
    while True:
        index = raw.find(b"PK\x03\x04", position)
        if index < 0:
            break
        struct.pack_into("<H", raw, index + 8, 99)
        position = index + 4
    position = 0
    while True:
        index = raw.find(b"PK\x01\x02", position)
        if index < 0:
            break
        struct.pack_into("<H", raw, index + 10, 99)
        position = index + 4
    return bytes(raw)


def _bad_filename_utf8():
    """ZIP с флагом UTF-8 у имени и невалидными UTF-8 байтами в имени."""
    raw = bytearray(_zip({"abc": b"hello"}, zipfile.ZIP_STORED))
    struct.pack_into("<H", raw, 6, 0x800)  # local header flags
    raw[30:33] = b"\xff\xfe\xfd"  # local filename
    central = raw.find(b"PK\x01\x02")
    struct.pack_into("<H", raw, central + 8, 0x800)
    raw[central + 46 : central + 49] = b"\xff\xfe\xfd"
    return bytes(raw)


def _epub_bytes():
    return _zip(
        {
            "META-INF/container.xml": CONTAINER,
            "c.opf": OPF,
            "ch1.xhtml": CHAPTER,
        }
    )


# --- .txt --------------------------------------------------------------------


def test_binary_txt_rejected():
    with pytest.raises(ExtractError):
        extract_document(bytes(range(256)) * 8, "book.txt")
    with pytest.raises(ExtractError):
        extract_document(b"\x00" * 512, "book.txt")


# --- EPUB --------------------------------------------------------------------


def test_epub_truncated_zip():
    with pytest.raises(EpubError):
        parse_epub(_epub_bytes()[:100])


def test_epub_corrupt_central_directory_utf8():
    # Конструктор ZipFile падал UnicodeDecodeError — теперь EpubError.
    with pytest.raises(EpubError):
        parse_epub(_bad_filename_utf8())
    with pytest.raises(ExtractError):
        extract_document(_bad_filename_utf8(), "book.epub")


def test_epub_unsupported_compression():
    broken = _unsupported_compression(_epub_bytes())
    with pytest.raises(EpubError):
        parse_epub(broken)
    with pytest.raises(ExtractError):
        extract_document(broken, "book.epub")


def test_epub_corrupt_member_crc():
    # Порча deflate посередине: чтение члена падало BadZipFile по CRC.
    broken = _flip(_epub_bytes(), len(_epub_bytes()) // 2)
    with pytest.raises(EpubError):
        parse_epub(broken)


def test_epub_garbage_container_and_opf():
    garbage_container = _zip(
        {"META-INF/container.xml": b"not xml <<<", "mimetype": b"application/epub+zip"}
    )
    with pytest.raises(EpubError):
        parse_epub(garbage_container)
    garbage_opf = _zip({"META-INF/container.xml": CONTAINER, "c.opf": b"<<<broken"})
    with pytest.raises(EpubError):
        parse_epub(garbage_opf)


def test_extract_cover_never_raises_on_broken_archive():
    broken = _unsupported_compression(_epub_bytes())
    assert extract_cover(broken) is None
    assert extract_cover(_bad_filename_utf8()) is None


# --- FB2 ---------------------------------------------------------------------


def test_fb2_zip_corrupt_member_zlib():
    good = _zip(
        {
            "book.fb2": b'<FictionBook xmlns="http://www.gdt.ru/FictionBook/2.0">'
            b"<body><section><p>" + b"word " * 2000 + b"</p></section></body></FictionBook>"
        }
    )
    broken = _flip(good, 40, 50)  # ранние байты сжатых данных
    with pytest.raises(Fb2Error):
        parse_fb2(broken)
    with pytest.raises(ExtractError):
        extract_document(broken, "book.fb2.zip")


def test_fb2_entity_bomb_rejected():
    entities = b'<!ENTITY e0 "01234567890123456789">'
    for level in range(1, 8):
        expansion = "".join(f"&e{level - 1};" for _ in range(10))
        entities += f'<!ENTITY e{level} "{expansion}">'.encode()
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE x ['
        + entities
        + b']><FictionBook xmlns="http://www.gdt.ru/FictionBook/2.0">'
        b"<body><section><p>&e7;</p></section></body></FictionBook>"
    )
    with pytest.raises(Fb2Error):
        parse_fb2(bomb)


def test_fb2_deep_sections_rejected():
    deep = (
        b'<FictionBook xmlns="http://www.gdt.ru/FictionBook/2.0"><body>'
        + b"<section>" * 2000
        + b"<p>deep</p>"
        + b"</section>" * 2000
        + b"</body></FictionBook>"
    )
    with pytest.raises(Fb2Error):
        parse_fb2(deep)


# --- DOCX / ODT / прочие ZIP --------------------------------------------------


def test_docx_unsupported_compression():
    broken = _unsupported_compression(_zip({"word/document.xml": b"<w:document/>"}))
    with pytest.raises(ExtractError, match="DOCX"):
        extract_document(broken, "book.docx")


def test_docx_deep_nesting_rejected():
    deep = b"<w:p>" * 3000 + b"text" + b"</w:p>" * 3000
    document = (
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/'
        b'wordprocessingml/2006/main"><w:body>'
        + deep
        + b"</w:body></w:document>"
    )
    with pytest.raises(ExtractError, match="DOCX"):
        extract_document(_zip({"word/document.xml": document}), "book.docx")


def test_odt_corrupt_member():
    good = _zip({"content.xml": b"<office:document-content/>" + b"q" * 4000})
    broken = _flip(good, 40, 50)
    with pytest.raises(ExtractError):
        extract_document(broken, "book.odt")


def test_zip_truncated_tail():
    good = _zip({"word/document.xml": b"<x/>"})
    with pytest.raises(ExtractError):
        extract_document(good[: len(good) // 2], "book.docx")


def test_unknown_zip_rejected():
    with pytest.raises(ExtractError):
        extract_document(_zip({"foo.bin": b"\x01\x02"}), "book.zip")
