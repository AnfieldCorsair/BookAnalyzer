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

import shutil
import sys
from pathlib import Path

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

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
        p
        for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in FONT_EXTENSIONS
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


def apply_interface_font() -> None:
    """Поставить шрифт интерфейса приложению целиком (семейство Literata).

    Размер и прочие метрики берём у текущего шрифта приложения (системные
    на платформе), меняем только семейство. Идемпотентно; без QApplication
    (юнит-контекст) — no-op.
    """
    app = QApplication.instance()
    if app is None:
        return
    font = app.font()
    font.setFamily(INTERFACE_FONT_FAMILY)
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
        Path(fonts_dir).mkdir(parents=True, exist_ok=True)
        register_fonts_in(Path(fonts_dir))
    apply_interface_font()


def font_families() -> list[str]:
    """Все доступные семейства: встроенные первыми, остальные — по алфавиту.

    Дубли с разным регистром схлопываются до первого написания.
    """
    if QApplication.instance() is None:
        return list(BUNDLED_FAMILIES)
    seen: dict[str, str] = {}
    for family in QFontDatabase.families():
        seen.setdefault(family.casefold(), family)
    bundled = [
        seen[key.casefold()] for key in BUNDLED_FAMILIES if key.casefold() in seen
    ]
    rest = sorted(
        (name for key, name in seen.items() if key not in {b.casefold() for b in bundled}),
        key=str.casefold,
    )
    return bundled + rest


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
