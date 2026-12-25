"""Настройки приложения (JSON) — порт ConfigManager из legacy.

Поведение повторяет оригинал: файл создаётся при первом запуске,
битый JSON молча игнорируется, отсутствующая тема откатывается к Dark.
Путь теперь можно передать явно (для тестов и будущего переезда на
platformdirs/QSettings в фазе PySide UI).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "keyword": "глава",
    "current_theme": "Dark",
    "font_family": "Georgia",
    "font_size": 14,
    "bookmarks": {},
}

# Цветовые темы legacy (Tk-ключи). В фазе PySide UI эти палитры лягут
# в основу QSS-тем Dark/Light/Sepia.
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


class ConfigManager:
    """JSON-конфиг с дефолтами; ``path`` относителен CWD по умолчанию (legacy)."""

    def __init__(self, path: str | Path = "config.json") -> None:
        self.path = Path(path)
        # Глубокая копия дефолтов: вложенный dict bookmarks нельзя шарить.
        self.config: dict[str, Any] = json.loads(json.dumps(DEFAULT_CONFIG))
        self.load_config()

    def load_config(self) -> None:
        if self.path.exists():
            try:
                with self.path.open("r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    self.config.update(loaded)
            except Exception:  # noqa: BLE001, S110 -- как в legacy: битый конфиг не должен ронять приложение
                pass
        else:
            self.save_config()

    def save_config(self) -> None:
        try:
            with self.path.open("w", encoding="utf-8") as fh:
                json.dump(self.config, fh, indent=4, ensure_ascii=False)
        except Exception:  # noqa: BLE001, S110 -- как в legacy: ошибка записи не должна ронять приложение
            pass

    def get_colors(self) -> dict[str, str]:
        return DEFAULT_THEMES.get(
            self.config.get("current_theme"), DEFAULT_THEMES["Dark"]
        )

    def get(self, key: str) -> Any:
        return self.config.get(key)

    def set(self, key: str, value: Any) -> None:
        self.config[key] = value
        self.save_config()

    def save_bookmark(self, filepath: str, chapter_idx: int, y_pos: float) -> None:
        if "bookmarks" not in self.config or not isinstance(
            self.config["bookmarks"], dict
        ):
            self.config["bookmarks"] = {}
        self.config["bookmarks"][filepath] = {
            "chapter": chapter_idx,
            "yview": y_pos,
        }
        self.save_config()

    def get_bookmark(self, filepath: str) -> dict[str, Any] | None:
        bookmarks = self.config.get("bookmarks", {})
        if not isinstance(bookmarks, dict):
            return None
        return bookmarks.get(filepath)
