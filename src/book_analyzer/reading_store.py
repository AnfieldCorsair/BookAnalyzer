# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Стор журнала чтения: версионированный JSON рядом с конфигом.

Формат файла (``reading_log.json``): ``{"version": 1, "sessions": [...]}``,
каждая сессия — словарь ``core.reading.ReadingSession``. Пишется редко —
один раз в конце читательской сессии (подпрыгиваний UI нет), читается
полностью при открытии страницы статистики. Битый файл или отдельные
битые записи приложение не роняют (та же философия, что у библиотеки),
перед перезаписью неполностью загруженного файла рядом остаётся
``reading_log.json.bak``. Путь задаёт ``ConfigManager.reading_log_path``.
"""

from __future__ import annotations

import json
import logging
import shutil
from contextlib import suppress
from pathlib import Path

from book_analyzer.core.reading import ReadingSession

STORE_VERSION = 1

logger = logging.getLogger(__name__)


class ReadingStore:
    """JSON-стор сессий чтения; путь файла задаёт вызывающий."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._sessions: list[ReadingSession] = []
        self.last_save_error: str | None = None
        self._needs_backup = False
        self.load()

    # --- загрузка -----------------------------------------------------------

    def load(self) -> None:
        self._sessions = []
        self._needs_backup = False
        if not self.path.exists():
            return
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:  # noqa: BLE001 -- как библиотека: не роняем приложение
            logger.warning("Файл журнала чтения %s бит — начинаем с пустого", self.path)
            self._needs_backup = True
            return
        if not isinstance(data, dict) or not isinstance(data.get("sessions"), list):
            logger.warning("Журнал чтения %s без списка sessions — игнорируем", self.path)
            self._needs_backup = True
            return
        version = data.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version > STORE_VERSION:
            logger.warning(
                "Неподдерживаемая версия журнала чтения %r в %s — не загружаю",
                version,
                self.path,
            )
            self._needs_backup = True
            return
        skipped = 0
        for entry in data["sessions"]:
            if not isinstance(entry, dict):
                skipped += 1
                continue
            try:
                self._sessions.append(ReadingSession.from_dict(entry))
            except (TypeError, ValueError) as exc:
                skipped += 1
                logger.warning("Пропускаю битую сессию в %s: %s", self.path, exc)
        if skipped:
            logger.warning("Пропущено битых сессий в %s: %d", self.path, skipped)
            self._needs_backup = True

    def _backup_before_overwrite(self) -> None:
        """Один раз перед перезаписью неполностью загруженного файла — ``.bak`` рядом."""
        if not self._needs_backup or not self.path.exists():
            return
        backup = self.path.with_name(self.path.name + ".bak")
        try:
            shutil.copyfile(self.path, backup)
        except OSError as exc:
            logger.warning("Не удалось сделать бэкап %s: %s", self.path, exc)
            return
        logger.info("Бэкап исходного файла журнала чтения: %s", backup)
        self._needs_backup = False

    # --- запись -------------------------------------------------------------

    def save(self) -> bool:
        """Записать стор; ``False`` + ``last_save_error`` при неудаче."""
        self.last_save_error = None
        tmp_path = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._backup_before_overwrite()
            payload = {
                "version": STORE_VERSION,
                "sessions": [session.to_dict() for session in self._sessions],
            }
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
            tmp_path.replace(self.path)
            return True
        except Exception as exc:  # noqa: BLE001 -- приложение не роняем, но сообщаем
            self.last_save_error = f"{type(exc).__name__}: {exc}"
            logger.warning("Не удалось сохранить журнал чтения в %s: %s", self.path, exc)
            with suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            return False

    # --- доступ -------------------------------------------------------------

    def list_sessions(self) -> list[ReadingSession]:
        """Все сессии по возрастанию начала."""
        return sorted(self._sessions, key=lambda s: s.started_at)

    def sessions_for_book(self, book_id: str, path: str = "") -> list[ReadingSession]:
        """Сессии одной книги (по book_id, с fallback на путь)."""
        return [
            session
            for session in self._sessions
            if (book_id and session.book_id == book_id)
            or (path and session.path == path and not book_id)
        ]

    def append_session(self, session: ReadingSession, *, save: bool = True) -> bool:
        """Добавить сессию (дубль по id не плодим) и при ``save`` записать файл."""
        if session.id and any(s.id == session.id for s in self._sessions):
            return True
        self._sessions.append(session)
        return self.save() if save else True
