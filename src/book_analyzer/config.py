# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Настройки приложения (JSON) — порт ConfigManager из legacy.

Поведение повторяет оригинал: файл создаётся при первом запуске,
отсутствующая тема откатывается к Dark; битый JSON — дефолты с сохранением
оригинала в ``.bak`` перед перезаписью, запись атомарна (tmp+replace).
Без явного пути конфиг лежит в платформенной папке приложения
(`default_config_path`); старый `./config.json` однократно мигрирует туда
(`resolve_config_path`), чтобы закладки пользователей legacy не потерялись.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_CONFIG: dict[str, Any] = {
    # Разделители глав — список слов (напр. ["глава", "часть"]); legacy-строка
    # "keyword" через запятую мигрируется в get_keywords() на лету.
    "keywords": ["глава"],
    "keyword": "глава",  # зеркало списка для совместимости со старыми конфигами
    "toc_mode": "auto",
    "toc_regex": "",
    "current_theme": "Dark",
    # Встроенная гарнитура (assets/fonts, OFL): одинаковый вид на всех ОС.
    "font_family": "Literata",
    "font_size": 14,
    # Межстрочный интервал читалки, % от одинарного.
    "line_spacing": 120,
    # Размер шрифта интерфейса приложения, пт; 0 — системный размер.
    "interface_font_size": 0,
    # Режим читалки: "chapters" (по главам) или "continuous" (лента).
    "reading_mode": "chapters",
    # Домашняя страница: последние открытые книги (пути, свежие первыми)
    # и последняя загруженная книга (автопродолжение при запуске).
    "recent_books": [],
    "last_book": None,
    # Типографика поверх глобальной, на книгу: {путь: {font_family?, ...}}.
    "book_typography": {},
    # Мета недавних книг для домашней страницы: {путь: {chapters, words}}.
    "book_meta": {},
    "bookmarks": {},
}

# Цветовые палитры тем (ключи унаследованы от Tk-версии);
# ui.theme строит из них QSS для Dark/Light/Sepia.
DEFAULT_THEMES: dict[str, dict[str, str]] = {
    "Dark": {
        "bg_main": "#2b2b2b", "fg_main": "#e0e0e0",
        "bg_entry": "#404040", "fg_entry": "#ffffff",
        "bg_text": "#1e1e1e", "fg_text": "#d4d4d4",
        "btn_bg": "#505050", "btn_fg": "#aaaaaa",
        "btn_fg_active": "#ffffff",
        "select_bg": "#2a5d8f",
        "highlight": "#3a3a3a",
        "sidebar_bg": "#252525",
        "scrollbar": "#404040",
        "scroll_thumb": "#606060",
        "scroll_active": "#808080",
    },
    "Sepia": {
        "bg_main": "#f4ecd8", "fg_main": "#5b4636",
        "bg_entry": "#e8dec0", "fg_entry": "#3e2f24",
        "bg_text": "#fdf6e3", "fg_text": "#3e2f24",
        "btn_bg": "#dcc8a0", "btn_fg": "#8b7666",
        "btn_fg_active": "#3e2f24",
        "select_bg": "#c19e68",
        "highlight": "#e4d6b6",
        "sidebar_bg": "#efe0c5",
        "scrollbar": "#f4ecd8",
        "scroll_thumb": "#dcc8a0",
        "scroll_active": "#cbb080",
    },
    "Light": {
        "bg_main": "#f0f0f0", "fg_main": "#000000",
        "bg_entry": "#ffffff", "fg_entry": "#000000",
        "bg_text": "#ffffff", "fg_text": "#000000",
        "btn_bg": "#e1e1e1", "btn_fg": "#777777",
        "btn_fg_active": "#000000",
        "select_bg": "#4a90e2",
        "highlight": "#dcdcdc",
        "sidebar_bg": "#e8e8e8",
        "scrollbar": "#f0f0f0",
        "scroll_thumb": "#cdcdcd",
        "scroll_active": "#a6a6a6",
    },
}


def default_config_path() -> Path:
    """Платформенный путь конфига: %APPDATA%/BookAnalyzer, ~/Library/…, $XDG_CONFIG_HOME/…"""
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        xdg = Path(os.environ.get("XDG_CONFIG_HOME") or "")
        # Относительный XDG_CONFIG_HOME по спеке игнорируется.
        base = xdg if xdg.is_absolute() else Path.home() / ".config"
    return base / "BookAnalyzer" / "config.json"


def resolve_config_path(path: str | Path | None = None) -> Path:
    """Итоговый путь конфига с одноразовой миграцией legacy `./config.json`."""
    if path is not None:
        return Path(path)
    target = default_config_path()
    legacy = Path("config.json")
    try:
        same_file = legacy.resolve() == target.resolve()
    except OSError:
        same_file = False
    if not same_file and legacy.exists() and not target.exists():
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(legacy, target)
        except OSError:
            pass
    return target


class ConfigManager:
    """JSON-конфиг с дефолтами; без ``path`` — платформенный путь с миграцией legacy."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.last_save_error: str | None = None
        self._needs_backup = False
        self.path = resolve_config_path(path)
        # Глубокая копия дефолтов: вложенный dict bookmarks нельзя шарить.
        self.config: dict[str, Any] = json.loads(json.dumps(DEFAULT_CONFIG))
        self.load_config()

    @property
    def fonts_dir(self) -> Path:
        """Папка пользовательских шрифтов рядом с ``config.json``."""
        return self.path.parent / "fonts"

    @property
    def annotations_path(self) -> Path:
        """Файл заметок рядом с ``config.json`` (см. annotations_store)."""
        return self.path.parent / "annotations.json"

    @property
    def undo_journal_path(self) -> Path:
        """Журнал отмен заметок рядом с ``config.json`` (см. annotations_store)."""
        return self.path.parent / "annotations_undo.json"

    @property
    def library_path(self) -> Path:
        """Файл библиотеки книг рядом с ``config.json`` (см. library_store)."""
        return self.path.parent / "library.json"

    @property
    def covers_dir(self) -> Path:
        """Папка файлов обложек библиотеки рядом с ``config.json``."""
        return self.path.parent / "covers"

    @property
    def reading_log_path(self) -> Path:
        """Файл журнала чтения рядом с ``config.json`` (см. reading_store)."""
        return self.path.parent / "reading_log.json"

    def load_config(self) -> None:
        if not self.path.exists():
            self.save_config()
            return
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                loaded = json.load(fh)
        except Exception as exc:  # noqa: BLE001 -- битый конфиг не должен ронять приложение
            # Не молчим и не затираем оригинал: со следующей записи он
            # уедет в config.json.bak (как у JSON-сторов).
            logger.warning(
                "Конфиг %s битый (%s) — начинаем с дефолтов, оригинал сохранится в .bak",
                self.path,
                exc,
            )
            self._needs_backup = True
            return
        if isinstance(loaded, dict):
            self.config.update(loaded)
            if "keywords" not in loaded and "keyword" in loaded:
                # Апгрейд старого конфига: файла со списком ещё нет,
                # дефолтный ["глава"] не должен затенять legacy-строку
                # keyword — get_keywords() разберёт её на лету.
                self.config.pop("keywords", None)
        else:
            logger.warning(
                "Конфиг %s не является объектом JSON — начинаем с дефолтов, "
                "оригинал сохранится в .bak",
                self.path,
            )
            self._needs_backup = True

    def _backup_before_overwrite(self) -> None:
        """Один раз перед перезаписью битого конфига — ``config.json.bak`` рядом."""
        if not self._needs_backup or not self.path.is_file():
            return
        backup = self.path.with_name(self.path.name + ".bak")
        try:
            shutil.copyfile(self.path, backup)
        except OSError as exc:
            logger.warning("Не удалось сделать бэкап %s: %s", self.path, exc)
            return  # флаг не сбрасываем: попробуем при следующем save
        logger.info("Бэкап исходного конфига: %s", backup)
        self._needs_backup = False

    def save_config(self) -> bool:
        """Атомарная запись как у сторов: tmp (с pid) + ``replace``.

        ``False`` + ``last_save_error`` при отказе — вызывающий (главное окно
        при выходе, диалог настроек, закладки) показывает это пользователю,
        а не глотает молча, как раньше прямой ``open("w")``.
        """
        self.last_save_error = None
        tmp_path = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._backup_before_overwrite()
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(self.config, fh, indent=4, ensure_ascii=False)
            tmp_path.replace(self.path)
            return True
        except Exception as exc:  # noqa: BLE001 -- приложение не роняем, но сообщаем
            self.last_save_error = f"{type(exc).__name__}: {exc}"
            logger.warning("Не удалось сохранить конфиг в %s: %s", self.path, exc)
            with suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            return False

    def get_colors(self) -> dict[str, str]:
        # Битый/legacy-тип темы (список, число): .get с нехешируемым ключом
        # ронял TypeError — любой не-строковый/неизвестный вариант значит Dark.
        theme = self.config.get("current_theme")
        if not isinstance(theme, str) or theme not in DEFAULT_THEMES:
            theme = "Dark"
        return DEFAULT_THEMES[theme]

    def get(self, key: str) -> Any:
        return self.config.get(key)

    def get_keywords(self) -> list[str]:
        """Ключевые слова-разделители глав как список (настройка ``keywords``).

        Совместимость: если списка ещё нет, legacy-строка ``keyword``
        ("глава, часть") разбивается по запятой/точке с запятой; пустой
        результат откатывается к ["глава"].
        """
        raw = self.config.get("keywords")
        if isinstance(raw, list):
            words = [str(part).strip() for part in raw if str(part).strip()]
            if words:
                return words
        legacy = self.config.get("keyword")
        if isinstance(legacy, str):
            words = [
                part.strip()
                for part in re.split(r"[,;]", legacy)
                if part.strip()
            ]
            if words:
                return words
        return ["глава"]

    def set_keywords(self, words) -> None:
        """Сохранить ключевые слова списком (+ legacy-строка для совместимости)."""
        cleaned = [str(part).strip() for part in words if str(part).strip()]
        if not cleaned:
            cleaned = ["глава"]
        self.set_many(
            {"keywords": cleaned, "keyword": ", ".join(cleaned)}
        )

    def chapter_options(self) -> dict[str, Any]:
        """Опции разбиения на главы для ``core.split_chapters`` одним вызовом."""
        mode = str(self.config.get("toc_mode") or "auto")
        if mode not in ("auto", "markers", "blank", "regex"):
            mode = "auto"
        pattern = str(self.config.get("toc_regex") or "") or None
        return {
            "keyword": self.get_keywords(),
            "mode": mode,
            "pattern": pattern,
        }

    def set(self, key: str, value: Any) -> None:
        self.config[key] = value
        self.save_config()

    def set_many(self, values: dict[str, Any]) -> None:
        """Несколько ключей одним сохранением (legacy писал файл на каждый set)."""
        self.config.update(values)
        self.save_config()

    def save_bookmark(
        self,
        filepath: str,
        chapter_idx: int,
        y_pos: float,
        chapter_id: str = "",
    ) -> None:
        if "bookmarks" not in self.config or not isinstance(
            self.config["bookmarks"], dict
        ):
            self.config["bookmarks"] = {}
        bookmark: dict[str, Any] = {
            "chapter": chapter_idx,
            "yview": y_pos,
        }
        if chapter_id:
            # Устойчивый id главы (EPUB spine href): индекс при
            # переупорядочивании глав может указать не туда, id — нет.
            bookmark["chapter_id"] = chapter_id
        self.config["bookmarks"][filepath] = bookmark
        self.save_config()

    def get_book_typography(self, filepath: str | None) -> dict[str, Any] | None:
        """Типографика книги (font_family/font_size/line_spacing) или None."""
        if not filepath:
            return None
        data = self.config.get("book_typography", {})
        if not isinstance(data, dict):
            return None
        entry = data.get(filepath)
        return dict(entry) if isinstance(entry, dict) else None

    def set_book_typography(
        self, filepath: str, values: dict[str, Any]
    ) -> dict[str, Any]:
        """Слить значения типографики книги в конфиг; вернуть запись книги."""
        data = self.config.get("book_typography")
        if not isinstance(data, dict):
            data = {}
            self.config["book_typography"] = data
        entry = data.get(filepath)
        merged = dict(entry) if isinstance(entry, dict) else {}
        merged.update(values)
        data[filepath] = merged
        self.save_config()
        return merged

    def get_bookmark(self, filepath: str) -> dict[str, Any] | None:
        bookmarks = self.config.get("bookmarks", {})
        if not isinstance(bookmarks, dict):
            return None
        entry = bookmarks.get(filepath)
        # Битый legacy-тип записи (строка/число): вызывающие зовут .get —
        # отдаём только словарь, иначе — как «закладки нет».
        return entry if isinstance(entry, dict) else None
