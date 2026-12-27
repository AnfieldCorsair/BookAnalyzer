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


# --- #19: языки uk/be/bg/sr, порог уверенности, запас UTF-16 ------------------

_UKRAINIAN = (
    "Він сказав, що не прийде, і вона залишилася одна. Ми були в той час "
    "у річки, і він дивився на воду, як думав про щось своє. Це було давно, "
    "але він пам'ятав все, як учора. Глава 2. Наступного дня він прийшов "
    "знову, і вона вже чекала його біля річки, а людина чекала там весь час."
)
_BELARUSIAN = (
    "Ён сказаў, што не прыйдзе, і яна засталася адна. Мы былі ў той час "
    "у ракі, і ён глядзеў на ваду, як думаў пра нешта сваё. Гэта было даўно, "
    "але ён памятаў усё, як учора. Глава 2. На наступны дзень ён прыйшоў "
    "зноў, і яна ўжо чакала яго каля ракі ўвесь час."
)
_BULGARIAN = (
    "Той каза, че няма да дойде, и тя остана сама. Ние бяхме тогава при "
    "реката и той гледаше водата, като мислеше за нещо свое. Това беше "
    "отдавна, но той помнеше всичко, като вчера. Глава 2. На следващия ден "
    "той дойде отново и тя вече го чакаше при реката през цялото време."
)
_SERBIAN = (
    "Он је рекао да неће доћи и она је остала сама. Ми смо били тада код "
    "реке и он је гледао воду као да је мислио о нечему свом. То је било "
    "давно, али он је памтио све као јуче. Глава 2. Следећег дана он је "
    "дошао поново и она га је већ чекала код реке."
)


def test_detect_ukrainian_belarusian_bulgarian_serbian():
    from book_analyzer.core import detect_encoding_detailed

    for language, text in (
        ("uk", _UKRAINIAN),
        ("be", _BELARUSIAN),
        ("bg", _BULGARIAN),
        ("sr", _SERBIAN),
    ):
        for encoding in ("cp1251", "utf-8"):
            result = detect_encoding_detailed(text.encode(encoding))
            assert result.encoding == encoding, (language, encoding, result)
            assert result.language == language, (language, encoding, result)
            assert result.confidence > 0.5


def test_detect_fallback_below_confidence_threshold():
    from book_analyzer.core import detect_encoding_detailed

    # Латиница без прозы на славянских языках: скоринг пуст → явный fallback.
    latin = detect_encoding_detailed(
        b"Hello world, this is a plain English text without any structure."
    )
    assert latin.encoding == "utf-8"
    assert latin.confidence == 0.0

    # Невалидный UTF-8 и пустой скоринг → legacy-fallback cp1251.
    broken = detect_encoding_detailed(b"\x80\x81\x82 abc")
    assert broken.encoding == "cp1251"
    assert broken.confidence == 0.0


def test_detect_utf16_short_book_scored_over_whole_file():
    from book_analyzer.core import detect_encoding, detect_encoding_detailed

    # Короткая книга целиком в образце: UTF-16LE без BOM распознаётся.
    short = "Глава 1\nОн сказал, что не придёт, и она ушла к реке."
    raw_le = short.encode("utf-16-le")
    assert detect_encoding(raw_le) == "utf-16-le"
    assert detect_encoding_detailed(raw_le).confidence > 0.8
    assert detect_encoding(short.encode("utf-16-be")) == "utf-16-be"


def test_detect_utf16_needs_margin_over_utf8():
    from book_analyzer.core import detect_encoding

    # Английский UTF-16LE без BOM: как UTF-8 байты валидны, а скоринг
    # славянской прозы у UTF-16 не набирается — запаса нет, остаётся UTF-8.
    english = "Hello world. This is a story about a river and a house by the water."
    assert detect_encoding(english.encode("utf-16-le")) == "utf-8"


def test_detect_bom_large_files_use_prefix_scoring():
    # rc1-fix-4 (perf #6): BOM-путь декодирует только префикс — результат
    # на файле больше префикса (_ENCODING_SAMPLE_SIZE*4) тот же.
    from book_analyzer.core import detect_encoding_detailed

    prose = (
        "Глава 1\nМама мыла раму, и сигнал пришёл в порт вовремя. "
        "Он сказал, что это было давно.\n" * 3000
    )
    for encoding, raw in [
        ("utf-16", prose.encode("utf-16")),
        ("utf-8-sig", b"\xef\xbb\xbf" + prose.encode("utf-8")),
    ]:
        detection = detect_encoding_detailed(raw)
        assert detection.encoding == encoding
        assert detection.language == "ru"
        assert detection.confidence == 1.0
        assert detection.best_score > 1000


def test_detect_utf8_validity_checked_on_sample():
    # rc1-fix-4 (perf #6): строгая валидация UTF-8 — по образцу, а не всего
    # файла; битый хвост при верном начале не уводит детект в legacy.
    from book_analyzer.core import detect_encoding

    prose = (
        "Глава 1\nМама мыла раму, и сигнал пришёл в порт вовремя. "
        "Он сказал, что это было давно, а она ответила, что время ещё есть.\n" * 200
    )
    raw = prose.encode("utf-8") + b"\xff\xfe\x98" + "битый хвост".encode()
    assert detect_encoding(raw) == "utf-8"
