# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Чтение книг: .txt (UTF-8 с fallback на CP1251, как в legacy) и .epub."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .epub import EpubError, epub_to_text, extract_cover, is_epub_bytes, parse_epub
from .fb2 import Fb2Error, fb2_to_text, is_fb2_bytes, parse_fb2
from .models import Chapter

__all__ = [
    "EpubError",
    "Fb2Error",
    "LoadedBook",
    "book_id_for_bytes",
    "book_id_for_path",
    "decode_book_bytes",
    "detect_encoding",
    "read_book",
    "read_book_bytes",
    "read_book_full",
    "read_book_full_detailed",
]


@dataclass(frozen=True)
class LoadedBook:
    """Результат одного чтения книги с диска — всё, что нужно библиотеке.

    ``format`` — ``"epub"``, ``"fb2"`` или ``"txt"``; ``title``/``author``
    только у EPUB (OPF) и FB2 (title-info), у .txt библиотека
    угадывает заголовок по тексту. ``cover`` — (байты, media-type)
    обложки EPUB/FB2 либо None.
    """

    text: str
    chapters: list[Chapter] | None
    book_id: str
    format: str
    title: str = ""
    author: str = ""
    cover: tuple[bytes, str] | None = None
    size_bytes: int = 0


def book_id_for_bytes(data: bytes) -> str:
    """Устойчивый id книги по содержимому (SHA-256).

    Не зависит от пути: один файл, переименованный/перенесённый, даст
    тот же id и те же заметки. На Android-порту десктопный путь не
    имеет смысла — id содержимого там первичен, путь вторичен.
    """
    return hashlib.sha256(data).hexdigest()


# Кэш book_id по файлу: ключ — (путь, размер, mtime_ns). Один и тот же
# файл опознаётся много раз за сессию (сидирование недавних, импорт
# папки, открытие в читалке, поиск по папкам) — без кэша каждый вызов
# перечитывал и перехэшировал весь файл. Ключ по mtime+size сам
# инвалидируется при изменении файла; кап на размер — сброс целиком
# (проще LRU для чисто перфоманс-кэша).
_BOOK_ID_CACHE_MAX = 4096
_book_id_cache: dict[tuple[str, int, int], str] = {}


def book_id_for_path(path: str | Path) -> str:
    """``book_id_for_bytes`` по файлу; пустой при ошибке чтения/отсутствии.

    Файл читается чанками (1 МиБ), хэш кэшируется по (путь, размер,
    mtime): повторный вызов для неизменённого файла — без чтения.
    """
    target = Path(path)
    try:
        stat = target.stat()
    except OSError:
        return ""
    key = (str(target), stat.st_size, stat.st_mtime_ns)
    cached = _book_id_cache.get(key)
    if cached is not None:
        return cached
    hasher = hashlib.sha256()
    try:
        with target.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                hasher.update(chunk)
    except OSError:
        return ""
    book_id = hasher.hexdigest()
    if len(_book_id_cache) >= _BOOK_ID_CACHE_MAX:
        _book_id_cache.clear()
    _book_id_cache[key] = book_id
    return book_id


# Частотные русские слова для эвристики legacy-кодировок: правильно
# декодированный текст прозы буквально напичкан ими, неверно — почти нет.
_RUSSIAN_COMMON_WORDS = (
    " в ", " не ", " что ", " он ", " на ", " с ", " к ", " у ", " о ",
    " и ", " а ", " но ", " да ", " то ", " как ", " его ", " она ",
    " они ", " мы ", " вы ", " это ", " все ", " так ", " же ", " если ",
    " когда ", " уже ", " еще ", " был ", " была ", " были ", " быть ",
    " весь ", " два ", " три ", " раз ", " при ", " под ", " над ",
    " для ", " между ", " через ", " после ", " перед ", " около ",
    " сказал ", " сказала ", " спросил ", " ответил ", " главу ",
    " главы ", " глава ", " книга ", " время ", " день ", " человек ",
)
_LEGACY_ENCODINGS = ("cp1251", "koi8-r", "cp866")
_ENCODING_SAMPLE_SIZE = 32_768


def _encoding_score(sample: str) -> int:
    """Очки правдоподобности русской прозы: частотные слова + доля кириллицы."""
    lowered = f" {sample.lower()} "
    score = sum(lowered.count(word) for word in _RUSSIAN_COMMON_WORDS)
    letters = sum(1 for ch in sample if ch.isalpha())
    cyrillic = sum(1 for ch in sample if "\u0400" <= ch <= "\u04ff")
    if letters and cyrillic / letters > 0.5:
        score += 5
    return score


def detect_encoding(data: bytes) -> str:
    """Определить кодировку текстовых байтов книги.

    Порядок эвристик: BOM (UTF-8/16/32) → строгий UTF-8 → выбор из
    CP1251 / KOI8-R / CP866 / UTF-16LE / UTF-16BE по образцу прозы
    (``_encoding_score``). При равенстве
    очков побеждает CP1251 — прежнее поведение fallback'а. Русские .txt с
    Флибусты и из старых архивов чаще всего KOI8-R или CP866, и до
    автоопределения читались кракозябрами CP1251.
    """
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "utf-32"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    # Все кандидаты соревнуются скорингом прозы. UTF-8 в гонке только
    # если проходит строгую проверку целиком; но и тогда может проиграть
    # UTF-16 без BOM: байты кириллического UTF-16LE все < 0x80 и формально
    # валидны как UTF-8 (текст из управляющих символов и латиницы), зато
    # скоринг настоящего UTF-16 набирает десятки очков за частотные слова.
    candidates: list[str] = []
    try:
        data.decode("utf-8")
        candidates.append("utf-8")
    except UnicodeDecodeError:
        pass
    candidates.extend(_LEGACY_ENCODINGS)
    candidates.extend(("utf-16-le", "utf-16-be"))
    sample = data[:_ENCODING_SAMPLE_SIZE]
    even_sample = sample[: len(sample) // 2 * 2]
    best = candidates[0]
    best_score = -1
    for encoding in candidates:
        chunk = even_sample if encoding.startswith("utf-16") else sample
        score = _encoding_score(chunk.decode(encoding, errors="replace"))
        if score > best_score:  # равенство очков — ранний кандидат (utf-8/cp1251)
            best, best_score = encoding, score
    return best


def decode_book_bytes(data: bytes) -> str:
    """Декодировать байты текстовой книги с автоопределением кодировки.

    BOM UTF-8 срезается (legacy читал с ``utf-8`` и оставлял ``\\ufeff`` —
    из-за этого заголовок «Глава 1» на первой строке мог не распознаться);
    далее работает ``detect_encoding`` (UTF-16, KOI8-R, CP866, CP1251).
    """
    return data.decode(detect_encoding(data), errors="replace")


def read_book_bytes(data: bytes) -> str:
    """Текст из байтов любого поддерживаемого формата (.txt или .epub)."""
    if is_fb2_bytes(data):  # раньше EPUB: .fb2.zip тоже ZIP с сигнатурой PK
        return fb2_to_text(parse_fb2(data))
    if is_epub_bytes(data):
        return epub_to_text(parse_epub(data))
    return decode_book_bytes(data)


def read_book(path: str | Path) -> str:
    """Прочитать книгу с диска (.txt: UTF-8 → CP1251; .epub: главы склеены)."""
    return read_book_bytes(Path(path).read_bytes())


def read_book_full(path: str | Path) -> tuple[str, list[Chapter] | None]:
    """(текст, главы-or-None) одним чтением файла.

    Для EPUB главы уже разбиты по spine (``None`` у .txt — их построит
    обычный ``split_chapters`` по ключевому слову).
    """
    data = Path(path).read_bytes()
    if is_fb2_bytes(data):
        book = parse_fb2(data)
        return fb2_to_text(book), list(book.chapters)
    if is_epub_bytes(data):
        book = parse_epub(data)
        return epub_to_text(book), list(book.chapters)
    return decode_book_bytes(data), None


def read_book_full_detailed(path: str | Path) -> LoadedBook:
    """``read_book_full`` плюс book_id, метаданные и обложка — одним чтением.

    Библиотека при загрузке книги не перечитывает файл ради хэша,
    заголовка или обложки: всё уже лежит в памяти ``data``.
    """
    data = Path(path).read_bytes()
    book_id = book_id_for_bytes(data)
    if is_fb2_bytes(data):
        fb2 = parse_fb2(data)
        return LoadedBook(
            text=fb2_to_text(fb2),
            chapters=list(fb2.chapters),
            book_id=book_id,
            format="fb2",
            title=fb2.title,
            author=fb2.author,
            cover=fb2.cover,
            size_bytes=len(data),
        )
    if is_epub_bytes(data):
        book = parse_epub(data)
        return LoadedBook(
            text=epub_to_text(book),
            chapters=list(book.chapters),
            book_id=book_id,
            format="epub",
            title=book.title,
            author=book.author,
            cover=extract_cover(data),
            size_bytes=len(data),
        )
    return LoadedBook(
        text=decode_book_bytes(data),
        chapters=None,
        book_id=book_id,
        format="txt",
        size_bytes=len(data),
    )
