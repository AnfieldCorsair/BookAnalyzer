# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Чтение книг: .txt (UTF-8 с fallback на CP1251, как в legacy) и .epub."""

from __future__ import annotations

import codecs
import hashlib
import os
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .epub import EpubError, epub_to_text, extract_cover, is_epub_bytes, parse_epub
from .fb2 import Fb2Error, fb2_to_text, is_fb2_bytes, parse_fb2
from .models import Chapter, join_chapters_with_spans

__all__ = [
    "EncodingDetection",
    "EpubError",
    "Fb2Error",
    "LoadedBook",
    "book_id_for_bytes",
    "book_id_for_path",
    "decode_book_bytes",
    "detect_encoding",
    "detect_encoding_detailed",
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
    # Спаны тел глав в ``text``, построенные при склейке (#21); None — не строились.
    chapter_spans: tuple[tuple[int, int], ...] | None = None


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


# Частотные слова славянских языков для эвристики legacy-кодировок:
# правильно декодированный текст прозы буквально напичкан ими, неверно —
# почти нет. Языки: ru/uk/be/bg/sr (кириллические книги legacy-архивов).
_LANGUAGE_COMMON_WORDS: dict[str, tuple[str, ...]] = {
    "ru": (
        " в ",
        " не ",
        " что ",
        " он ",
        " на ",
        " с ",
        " к ",
        " у ",
        " о ",
        " и ",
        " а ",
        " но ",
        " да ",
        " то ",
        " как ",
        " его ",
        " она ",
        " они ",
        " мы ",
        " вы ",
        " это ",
        " все ",
        " так ",
        " же ",
        " если ",
        " когда ",
        " уже ",
        " еще ",
        " был ",
        " была ",
        " были ",
        " быть ",
        " весь ",
        " два ",
        " три ",
        " раз ",
        " при ",
        " под ",
        " над ",
        " для ",
        " между ",
        " через ",
        " после ",
        " перед ",
        " около ",
        " сказал ",
        " сказала ",
        " спросил ",
        " ответил ",
        " главу ",
        " главы ",
        " глава ",
        " книга ",
        " время ",
        " день ",
        " человек ",
    ),
    "uk": (
        " в ",
        " не ",
        " що ",
        " він ",
        " на ",
        " з ",
        " до ",
        " у ",
        " про ",
        " і ",
        " а ",
        " але ",
        " так ",
        " це ",
        " всі ",
        " коли ",
        " вже ",
        " був ",
        " була ",
        " були ",
        " бути ",
        " весь ",
        " два ",
        " три ",
        " раз ",
        " при ",
        " під ",
        " над ",
        " для ",
        " між ",
        " через ",
        " після ",
        " перед ",
        " біля ",
        " сказав ",
        " запитав ",
        " відповів ",
        " глава ",
        " книги ",
        " книга ",
        " час ",
        " день ",
        " людина ",
        " ще ",
        " його ",
        " вона ",
        " вони ",
        " ми ",
        " ви ",
    ),
    "be": (
        " у ",
        " не ",
        " што ",
        " ён ",
        " на ",
        " з ",
        " да ",
        " пра ",
        " і ",
        " а ",
        " але ",
        " так ",
        " гэта ",
        " усе ",
        " калі ",
        " ужо ",
        " быў ",
        " была ",
        " былі ",
        " быць ",
        " увесь ",
        " два ",
        " тры ",
        " раз ",
        " пры ",
        " пад ",
        " над ",
        " для ",
        " між ",
        " праз ",
        " пасля ",
        " перад ",
        " каля ",
        " сказаў ",
        " спытаў ",
        " адказаў ",
        " глава ",
        " кнігі ",
        " кніга ",
        " час ",
        " дзень ",
        " чалавек ",
        " яшчэ ",
        " яго ",
        " яна ",
        " яны ",
        " мы ",
        " вы ",
    ),
    "bg": (
        " в ",
        " не ",
        " че ",
        " той ",
        " на ",
        " с ",
        " към ",
        " у ",
        " за ",
        " и ",
        " а ",
        " но ",
        " да ",
        " то ",
        " как ",
        " е ",
        " се ",
        " от ",
        " до ",
        " при ",
        " под ",
        " над ",
        " за ",
        " между ",
        " през ",
        " след ",
        " преди ",
        " около ",
        " каза ",
        " попита ",
        " отговори ",
        " глава ",
        " книга ",
        " време ",
        " ден ",
        " човек ",
        " още ",
        " беше ",
        " бяха ",
        " бъде ",
        " целият ",
        " два ",
        " три ",
        " пъти ",
        " това ",
        " всички ",
        " така ",
        " вече ",
        " когато ",
        " ако ",
        " той ",
        " тя ",
        " те ",
        " ние ",
        " вие ",
    ),
    "sr": (
        " у ",
        " не ",
        " што ",
        " он ",
        " на ",
        " са ",
        " ка ",
        " о ",
        " и ",
        " а ",
        " али ",
        " да ",
        " то ",
        " како ",
        " је ",
        " се ",
        " од ",
        " до ",
        " при ",
        " под ",
        " над ",
        " за ",
        " између ",
        " кроз ",
        " после ",
        " пре ",
        " око ",
        " рекао ",
        " питао ",
        " одговорио ",
        " глава ",
        " књига ",
        " време ",
        " дан ",
        " човек ",
        " још ",
        " био ",
        " била ",
        " били ",
        " бити ",
        " цео ",
        " два ",
        " три ",
        " пута ",
        " ово ",
        " сви ",
        " тако ",
        " већ ",
        " када ",
        " ако ",
        " она ",
        " они ",
        " ми ",
        " ви ",
        " његов ",
    ),
}
# Буквы, характерные для языка (учитываются вдобавок к словам).
_LANGUAGE_DISTINCTIVE: dict[str, str] = {
    "ru": "ыэёъ",
    "uk": "іїєґ",
    "be": "іў",
    "bg": "ъ",
    "sr": "ђћџјљњ",
}
_LEGACY_ENCODINGS = ("cp1251", "koi8-r", "cp866")
_ENCODING_SAMPLE_SIZE = 32_768
# Карта слово -> языки для подсчёта частотных слов (perf #6): ``str.count``
# вызывается один раз на УНИКАЛЬНОЕ слово (176), а не на каждую языковую
# пару (263 вхождения в списках) — слова, общие у языков (напр. « глава »),
# раньше считались по разу для каждого языка.
_WORD_LANGUAGES: dict[str, tuple[str, ...]] = {}
for _language, _words in _LANGUAGE_COMMON_WORDS.items():
    for _word in _words:
        _WORD_LANGUAGES[_word] = _WORD_LANGUAGES.get(_word, ()) + (_language,)
# Таблица для подсчёта кириллицы через translate (C-проход без списка
# совпадений regex): кириллица удаляется, разница длин — её число.
_CYRILLIC_REMOVE_TABLE = {code: None for code in range(0x0400, 0x0500)}
# Порог уверенности детектора: ниже — явный fallback (utf-8 при строгой
# валидности, иначе cp1251), а не «кто набрал хоть что-то». Единица счёта —
# частотное слово (=10 очков), порог ~3 слова прозы на образец.
_ENCODING_MIN_SCORE = 30
# UTF-16 без BOM обязан обойти UTF-8 с запасом: кириллический UTF-16LE
# формально валиден как UTF-8, но настоящий UTF-16 набирает кратно больше.
_UTF16_OVER_UTF8_MARGIN = 2.0


@dataclass(frozen=True)
class EncodingDetection:
    """Итог автоопределения: кодировка, язык образца, уверенность 0..1.

    ``confidence`` — доля лучшего счёта против ближайшего соперника
    (``best / (best + runner_up)``); 0.0 — сработал явный пороговый
    fallback, прозовых доказательств не нашлось.
    """

    encoding: str
    language: str = ""
    confidence: float = 0.0
    best_score: int = 0
    runner_up_score: int = 0


def _best_language_score(text: str) -> tuple[int, str]:
    """Лучший (счёт, язык) по всем языковым образцам декодированного текста.

    Частотные слова ×10 + бонус за долю кириллицы + характерные буквы
    (бонус букв ограничен: это тай-брейк между языками, а не доминанта —
    иначе модзибаке, UTF-8, прочитанный как CP1251, набирал бы очки за «ъ»
    из байтов продолжения больше, чем верный текст).

    Метрики считаются один раз на кандидата (perf #6): частотные слова —
    ``str.count`` по уникальному словарю из 176 слов вместо 263 пар
    (слово→язык), кириллица — через ``translate``. Значения счёта при этом
    бит-в-бит прежние (проверено на корпусе всех кодировок — см. тесты).
    """
    lowered = f" {text.lower()} "
    letters = sum(map(str.isalpha, text))
    cyrillic = len(text) - len(text.translate(_CYRILLIC_REMOVE_TABLE))
    word_counts = {word: lowered.count(word) for word in _WORD_LANGUAGES}
    cyrillic_bonus = 5 if letters and cyrillic / letters > 0.5 else 0
    best_score, best_lang = -1, "ru"
    for language, words in _LANGUAGE_COMMON_WORDS.items():
        score = 10 * sum(word_counts[word] for word in words)
        score += cyrillic_bonus
        score += min(
            10,
            sum(lowered.count(ch) for ch in _LANGUAGE_DISTINCTIVE[language]),
        )
        if score > best_score:
            best_score, best_lang = score, language
    return best_score, best_lang


def detect_encoding_detailed(data: bytes) -> EncodingDetection:
    """Определить кодировку текстовых байтов книги с уверенностью и языком.

    Порядок эвристик: BOM (UTF-8/16/32) → соревнование кандидатов
    (строгий UTF-8 / CP1251 / KOI8-R / CP866 / UTF-16LE / UTF-16BE)
    скорингом прозы по образцам ru/uk/be/bg/sr → при счёте победителя
    ниже порога явный fallback (UTF-8, если байты валидны как UTF-8,
    иначе CP1251). UTF-16 без BOM должен обойти UTF-8 с запасом
    ``_UTF16_OVER_UTF8_MARGIN``. Короткие книги (≤ образца) скорингуются
    целиком, длинные — по первым ``_ENCODING_SAMPLE_SIZE`` байтам.
    """
    bom_encoding = None
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        bom_encoding = "utf-32"
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        bom_encoding = "utf-16"
    elif data.startswith(b"\xef\xbb\xbf"):
        bom_encoding = "utf-8-sig"
    sample = data[:_ENCODING_SAMPLE_SIZE]  # короткая книга — целиком
    even_sample = sample[: len(sample) // 2 * 2]
    if bom_encoding is not None:
        # Декодируем только префикс, достаточный для образца символов:
        # полный текст ради языка не нужен (perf #6), а скоринг по первым
        # 32K символам от этого не отличается (декодирование префикса —
        # префикс полного декодирования). 128 КБ гарантируют ≥32K символов
        # у любой из BOM-кодировок (худший случай — 4 байта/символ).
        unit = {"utf-8-sig": 1, "utf-16": 2, "utf-32": 4}[bom_encoding]
        prefix_len = min(len(data), _ENCODING_SAMPLE_SIZE * 4)
        prefix_len -= prefix_len % unit
        text = data[:prefix_len].decode(bom_encoding, errors="replace")
        score, language = _best_language_score(text[:_ENCODING_SAMPLE_SIZE])
        return EncodingDetection(bom_encoding, language, 1.0, score, 0)

    # Валидность UTF-8 проверяем по образцу инкрементным декодером
    # (perf #6): полный строгий проход по файлу в десятки МБ ради флага
    # не нужен — скоринг всё равно по образцу, а хвост с битыми байтами
    # финальное декодирование заменит на �. Неполная trailing-последовательность
    # на границе образца буферизуется декодером и валидности не мешает.
    utf8_valid = True
    try:
        codecs.getincrementaldecoder("utf-8")().decode(sample)
    except UnicodeDecodeError:
        utf8_valid = False
    candidates: list[str] = (
        (["utf-8"] if utf8_valid else []) + list(_LEGACY_ENCODINGS) + ["utf-16-le", "utf-16-be"]
    )
    scored: list[tuple[int, str, str]] = []  # (счёт, кодировка, язык)
    for encoding in candidates:
        chunk = even_sample if encoding.startswith("utf-16") else sample
        text = chunk.decode(encoding, errors="replace")
        score, language = _best_language_score(text)
        scored.append((score, encoding, language))
    # Победитель — максимум счёта; равенство очков — ранний кандидат.
    order = {name: index for index, name in enumerate(candidates)}
    ranked = sorted(scored, key=lambda item: (-item[0], order[item[1]]))
    best_score, best_encoding, best_language = ranked[0]
    runner_up = ranked[1][0] if len(ranked) > 1 else 0

    if best_encoding.startswith("utf-16") and utf8_valid:
        utf8_score = next(score for score, name, _ in scored if name == "utf-8")
        if best_score < utf8_score * _UTF16_OVER_UTF8_MARGIN:
            return EncodingDetection("utf-8", best_language, 0.0, utf8_score, best_score)

    if best_score < _ENCODING_MIN_SCORE:
        fallback = "utf-8" if utf8_valid else "cp1251"
        return EncodingDetection(fallback, best_language, 0.0, best_score, runner_up)

    confidence = best_score / (best_score + runner_up) if best_score else 0.0
    return EncodingDetection(best_encoding, best_language, confidence, best_score, runner_up)


def detect_encoding(data: bytes) -> str:
    """Определить кодировку текстовых байтов книги (см. ``detect_encoding_detailed``)."""
    return detect_encoding_detailed(data).encoding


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
        fb2_book = parse_fb2(data)
        return fb2_to_text(fb2_book), list(fb2_book.chapters)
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
        fb2_text, fb2_spans = join_chapters_with_spans(fb2.chapters)
        return LoadedBook(
            text=fb2_text,
            chapters=list(fb2.chapters),
            book_id=book_id,
            format="fb2",
            title=fb2.title,
            author=fb2.author,
            cover=fb2.cover,
            size_bytes=len(data),
            chapter_spans=fb2_spans,
        )
    if is_epub_bytes(data):
        book = parse_epub(data)
        epub_text, epub_spans = join_chapters_with_spans(book.chapters)
        return LoadedBook(
            text=epub_text,
            chapters=list(book.chapters),
            book_id=book_id,
            format="epub",
            title=book.title,
            author=book.author,
            cover=extract_cover(data),
            size_bytes=len(data),
            chapter_spans=epub_spans,
        )
    return LoadedBook(
        text=decode_book_bytes(data),
        chapters=None,
        book_id=book_id,
        format="txt",
        size_bytes=len(data),
    )


def write_book_text(path: str | Path, text: str) -> None:
    """Атомарно записать текст книги в файл (UTF-8, временный файл + замена).

    Редактирование книги (пост-бета): правки сохраняются как UTF-8 независимо
    от исходной кодировки — детерминированно и без потерь символов, ценой
    смены байтов файла (и, значит, ``book_id``: это честно подсвечено диалогом).
    """
    target = Path(path)
    tmp_path = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        tmp_path.write_text(text, encoding="utf-8")
        tmp_path.replace(target)
    except OSError:
        with suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise
