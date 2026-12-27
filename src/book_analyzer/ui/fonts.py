# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Шрифты читалки: встроенные (OFL), системные и пользовательские файлы.

Встроенные гарнитуры (Literata, PT Serif — полные наборы с кириллицей,
лицензия SIL OFL 1.1, тексты лежат рядом в ``assets/fonts``) регистрируются
через ``QFontDatabase.addApplicationFont`` при старте приложения.
Пользователь может импортировать свои ``.ttf/.otf/.ttc`` — файл копируется
в папку ``fonts/`` рядом с ``config.json`` и подхватывается при следующих
запусках (туда же можно просто положить файлы шрифтов вручную).
"""

from __future__ import annotations

import logging
import shutil
import struct
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QComboBox

logger = logging.getLogger(__name__)

FONT_EXTENSIONS = (".ttf", ".otf", ".ttc")
# Встроенные семейства в начале списка выбора — одинаковый вид на любой ОС.
BUNDLED_FAMILIES = ("Literata", "PT Serif")
# Шрифт интерфейса — та же встроенная Literata (как читалка по умолчанию):
# одинаковый вид на любой ОС вместо системного шрифта Qt.
INTERFACE_FONT_FAMILY = "Literata"

_REGISTERED_DIRS: set[Path] = set()


def bundled_fonts_dir() -> Path:
    """Папка встроенных шрифтов (в exe — внутри ``sys._MEIPASS``)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass) / "book_analyzer" / "assets" / "fonts"
    return Path(__file__).resolve().parent.parent / "assets" / "fonts"


def iter_font_files(directory: Path) -> list[Path]:
    """Файлы шрифтов в папке (без рекурсии), отсортированные по имени."""
    if not directory.is_dir():
        return []
    return sorted(
        p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in FONT_EXTENSIONS
    )


def register_font_file(path: Path) -> list[str]:
    """Зарегистрировать один файл шрифта; вернуть семейства (пусто при отказе)."""
    if QApplication.instance() is None:
        return []
    font_id = QFontDatabase.addApplicationFont(str(path))
    if font_id < 0:
        return []
    return list(QFontDatabase.applicationFontFamilies(font_id))


def register_fonts_in(directory: Path) -> list[str]:
    """Зарегистрировать все шрифты папки один раз за процесс."""
    directory = Path(directory)
    if directory in _REGISTERED_DIRS:
        return []
    _REGISTERED_DIRS.add(directory)
    families: list[str] = []
    for path in iter_font_files(directory):
        families.extend(register_font_file(path))
    return families


def apply_interface_font(point_size: int | None = None) -> None:
    """Поставить шрифт интерфейса приложению целиком (семейство Literata).

    Размер по умолчанию — системный (текущий шрифт приложения);
    ``point_size`` > 0 задаёт размер из настройки «Размер интерфейса».
    Идемпотентно; без QApplication (юнит-контекст) — no-op.
    """
    app = QApplication.instance()
    if app is None:
        return
    font = app.font()
    font.setFamily(INTERFACE_FONT_FAMILY)
    if point_size:
        font.setPointSize(point_size)
    app.setFont(font)


def ensure_fonts_registered(config: object | None = None) -> None:
    """Зарегистрировать встроенные и пользовательские шрифты (идемпотентно).

    Пользовательская папка — ``fonts/`` рядом с конфигом; создаётся при
    первом запуске, чтобы было видно, куда класть свои гарнитуры.
    Здесь же ставится шрифт интерфейса: регистрация вызывается из каждого
    окна на старте, так Literata применяется и в приложении, и в скрипте
    скриншотов одинаково.
    """
    register_fonts_in(bundled_fonts_dir())
    fonts_dir = getattr(config, "fonts_dir", None)
    if fonts_dir is not None:
        try:
            Path(fonts_dir).mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # недоступная папка не должна ронять старт
            logger.warning("Не удалось создать папку шрифтов %s: %s", fonts_dir, exc)
        else:
            register_fonts_in(Path(fonts_dir))
    interface_size: int | None = None
    get = getattr(config, "get", None)
    if callable(get):
        try:
            interface_size = int(get("interface_font_size") or 0) or None
        except (TypeError, ValueError):
            interface_size = None
    apply_interface_font(interface_size)


def font_families() -> list[str]:
    """Все доступные семейства: встроенные первыми, остальные — по алфавиту.

    Дубли с разным регистром схлопываются до первого написания.
    """
    if QApplication.instance() is None:
        return list(BUNDLED_FAMILIES)
    seen: dict[str, str] = {}
    for family in QFontDatabase.families():
        seen.setdefault(family.casefold(), family)
    bundled = [seen[key.casefold()] for key in BUNDLED_FAMILIES if key.casefold() in seen]
    rest = sorted(
        (name for key, name in seen.items() if key not in {b.casefold() for b in bundled}),
        key=str.casefold,
    )
    return bundled + rest


def set_combo_font_previews(combo: QComboBox) -> None:
    """Каждый пункт комбобокса отрисовать своим семейством (#57).

    Выпадающий список становится образцом гарнитур: видно и начертание,
    и отсутствие кириллицы (квадраты/подмены) до выбора.
    """
    for index in range(combo.count()):
        combo.setItemData(index, QFont(combo.itemText(index)), Qt.ItemDataRole.FontRole)


# Пробники кириллицы в cmap: по одной букве верхнего и нижнего регистра.
_CYRILLIC_PROBES = (0x0414, 0x044F)  # «Д», «я»


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from(">H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from(">I", data, offset)[0]


def _sfnt_offsets(data: bytes) -> list[int]:
    """Смещения таблиц шрифтов файла (несколько — у коллекции .ttc)."""
    if data[:4] == b"ttcf":
        count = _u32(data, 8)
        return [_u32(data, 12 + 4 * index) for index in range(count)]
    return [0]


def _find_table(data: bytes, font_offset: int, tag: bytes) -> tuple[int, int] | None:
    """(смещение, длина) таблицы в каталоге шрифта или None."""
    for index in range(_u16(data, font_offset + 4)):
        record = font_offset + 12 + 16 * index
        if data[record : record + 4] == tag:
            return _u32(data, record + 8), _u32(data, record + 12)
    return None


def _cmap_subtables(data: bytes, cmap_offset: int, cmap_length: int) -> list[tuple[int, int]]:
    """Подтаблицы cmap форматов 4/12, лучшие (Unicode) первыми."""
    if cmap_length < 4:
        return []
    ranked: list[tuple[int, int, int]] = []
    for index in range(_u16(data, cmap_offset + 2)):
        record = cmap_offset + 4 + 8 * index
        platform, encoding = _u16(data, record), _u16(data, record + 2)
        offset = cmap_offset + _u32(data, record + 4)
        if offset + 2 > len(data):
            continue
        fmt = _u16(data, offset)
        if fmt not in (4, 12):
            continue
        if (platform, encoding) == (3, 10):
            rank = 0
        elif platform == 0:
            rank = 1
        elif (platform, encoding) == (3, 1):
            rank = 2
        else:
            rank = 3
        ranked.append((rank, offset, fmt))
    ranked.sort()
    return [(offset, fmt) for _rank, offset, fmt in ranked]


def _cmap4_contains(data: bytes, offset: int, codepoint: int) -> bool:
    """Есть ли глиф в подтаблице формата 4 (сегменты + idDelta/idRangeOffset)."""
    seg_count = _u16(data, offset + 6) // 2
    end_offset = offset + 14
    start_offset = end_offset + 2 * seg_count + 2  # массив endCode + reservedPad
    delta_offset = start_offset + 2 * seg_count
    range_offset = delta_offset + 2 * seg_count
    low, high = 0, seg_count - 1
    while low <= high:
        middle = (low + high) // 2
        if codepoint > _u16(data, end_offset + 2 * middle):
            low = middle + 1
        elif codepoint < _u16(data, start_offset + 2 * middle):
            high = middle - 1
        else:
            delta = struct.unpack_from(">h", data, delta_offset + 2 * middle)[0]
            range_shift = _u16(data, range_offset + 2 * middle)
            if range_shift == 0:
                return (codepoint + delta) & 0xFFFF != 0
            glyph_offset = (
                range_offset
                + 2 * middle
                + range_shift
                + 2 * (codepoint - _u16(data, start_offset + 2 * middle))
            )
            return _u16(data, glyph_offset) != 0
    return False


def _cmap12_contains(data: bytes, offset: int, codepoint: int) -> bool:
    """Есть ли глиф в подтаблице формата 12 (группы диапазонов)."""
    groups_offset = offset + 16
    low, high = 0, _u32(data, offset + 12) - 1
    while low <= high:
        middle = (low + high) // 2
        group = groups_offset + 12 * middle
        start, end, first_glyph = _u32(data, group), _u32(data, group + 4), _u32(data, group + 8)
        if codepoint < start:
            high = middle - 1
        elif codepoint > end:
            low = middle + 1
        else:
            return first_glyph + (codepoint - start) != 0
    return False


def font_supports_cyrillic(path: str | Path) -> bool:
    """Есть ли в файле шрифта базовые глифы кириллицы (разбор cmap, без Qt).

    Проверка по cmap надёжнее Qt-эвристик (`QFontMetrics.inFont` на части
    сборок врёт для не-латиницы) и одинакова на всех платформах. Смотрим
    лучшую Unicode-подтаблицу каждого шрифта файла (у .ttc — всех лиц).
    Любая ошибка разбора/чтения — ``True``: ложно предупреждать не стоит,
    шрифт на этот момент уже принят Qt.
    """
    try:
        data = Path(path).read_bytes()
    except OSError:
        return True
    saw_subtable = False
    try:
        for font_offset in _sfnt_offsets(data):
            table = _find_table(data, font_offset, b"cmap")
            if table is None:
                continue
            subtables = _cmap_subtables(data, table[0], table[1])
            if not subtables:
                continue
            saw_subtable = True
            sub_offset, fmt = subtables[0]
            contains = _cmap4_contains if fmt == 4 else _cmap12_contains
            if all(contains(data, sub_offset, cp) for cp in _CYRILLIC_PROBES):
                return True
    except (IndexError, OverflowError, struct.error):
        return True
    return not saw_subtable


def validate_font_file(source: str | Path) -> Path:
    """Проверить, что это существующий файл шрифта; иначе ``ValueError``."""
    path = Path(source)
    if not path.is_file():
        raise ValueError(f"Файл не найден: {path}")
    if path.suffix.lower() not in FONT_EXTENSIONS:
        allowed = ", ".join(FONT_EXTENSIONS)
        raise ValueError(f"Поддерживаются только шрифты {allowed}: {path.name}")
    return path


def import_font_file(source: str | Path, fonts_dir: str | Path) -> list[str]:
    """Импортировать шрифт в пользовательскую папку и зарегистрировать его.

    Возвращает семейства из файла. ``ValueError`` — неподдерживаемый файл
    или Qt не смог его загрузить.
    """
    path = validate_font_file(source)
    destination_dir = Path(fonts_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / path.name
    try:
        same_file = destination.resolve() == path.resolve()
    except OSError:
        same_file = False
    if not same_file:
        shutil.copyfile(path, destination)
    families = register_font_file(destination)
    if not families:
        raise ValueError(f"Не удалось загрузить шрифт: {path.name}")
    return families
