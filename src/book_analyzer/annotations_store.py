# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Хранилище заметок: версионированный JSON рядом с конфигом (рядом с ``config.json``).

Формат файла (``annotations.json``): ``{"version": 1, "annotations": [...]}``,
каждая запись — словарь ``core.annotations.Annotation``. Битый файл не роняет
приложение: начинается с пустого списка (та же философия, что у ConfigManager),
но битые записи пропускаются по одной с логом, а перед первой перезаписью
неполностью загруженного файла рядом остаётся ``annotations.json.bak``.
Платформенную часть (путь) задаёт ``ConfigManager.annotations_path``, домен —
``core.annotations``: на Android-порту тот же JSON читается локальным стором.
"""

from __future__ import annotations

import json
import logging
import shutil
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

from book_analyzer.core.annotations import (
    Annotation,
    find_duplicate,
    sort_annotations,
)

STORE_VERSION = 1

logger = logging.getLogger(__name__)


def normalize_book_path(path: str | Path | None) -> str:
    """Канонический вид пути книги для сравнения/хранения.

    Один и тот же файл, заданный относительным и абсолютным путём, должен
    давать один набор заметок. ``book_id`` по хэшу содержимого — следующий
    шаг (нужен порту, где десктопный путь не имеет смысла); пока — resolve.
    """
    if path is None:
        return ""
    text = str(path).strip()
    if not text:
        return ""
    try:
        normalized = str(Path(text).expanduser().resolve())
    except (OSError, RuntimeError):
        normalized = text
    # На Windows файловая система регистронезависима.
    return normalized.casefold() if sys.platform.startswith("win") else normalized


class AnnotationStore:
    """JSON-стор аннотаций; путь задаётся вызывающим.

    Ошибки записи не глотаются молча: ``save()`` возвращает ``bool``,
    пишет причину в ``last_save_error`` и в лог (UI показывает её
    пользователю). Файл пишется через временный + ``replace``.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._annotations: list[Annotation] = []
        self.last_save_error: str | None = None
        self._needs_backup = False
        self.load()

    # --- загрузка -----------------------------------------------------------

    def load(self) -> None:
        self._annotations = []
        self._needs_backup = False
        if not self.path.exists():
            return
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:  # noqa: BLE001 -- как в ConfigManager: не роняем приложение
            logger.warning("Файл заметок %s бит — начинаем с пустого списка", self.path)
            self._needs_backup = True
            return
        entries = self._payload_annotations(data)
        if entries is None:
            return
        skipped = 0
        for entry in entries:
            if not isinstance(entry, dict):
                skipped += 1
                continue
            try:
                annotation = Annotation.from_dict(entry)
            except (TypeError, ValueError) as exc:
                skipped += 1
                logger.warning("Пропускаю битую запись заметки в %s: %s", self.path, exc)
                continue
            if annotation.book_path:
                annotation.book_path = normalize_book_path(annotation.book_path)
            self._annotations.append(annotation)
        if skipped:
            logger.warning(
                "Пропущено битых записей заметок в %s: %d", self.path, skipped
            )
            self._needs_backup = True

    def _payload_annotations(self, data: Any) -> list[Any] | None:
        """Список записей или ``None``, если файл целиком неприемлем."""
        if not isinstance(data, dict):
            logger.warning("Файл заметок %s не словарь — игнорируем", self.path)
            self._needs_backup = True
            return None
        migrated = self._migrate(data)
        if migrated is None:
            self._needs_backup = True
            return None
        raw = migrated.get("annotations")
        if not isinstance(raw, list):
            logger.warning("Файл заметок %s без списка annotations — игнорируем", self.path)
            self._needs_backup = True
            return None
        return raw

    def _migrate(self, data: dict[str, Any]) -> dict[str, Any] | None:
        """Проверка версии и заготовка миграций формата стора.

        Версия выше текущей (напр. файл от будущего приложения) молча как
        текущая не читается — возвращаем ``None`` и сохраняем оригинал
        бэкапом при перезаписи. Когда появится версия 2, миграции
        добавляются цепочкой здесь: ``_migrate_v1_to_v2`` и т.д.
        """
        version = data.get("version")
        if version == STORE_VERSION and not isinstance(version, bool):
            return data
        logger.warning(
            "Неподдерживаемая версия файла заметок %s в %s — не загружаю",
            version,
            self.path,
        )
        return None

    def _backup_before_overwrite(self) -> None:
        """Один раз перед перезаписью неполностью загруженного файла —
        ``<имя>.bak`` рядом, чтобы тихая перезапись не стёрла данные."""
        if not self._needs_backup or not self.path.exists():
            return
        backup = self.path.with_name(self.path.name + ".bak")
        try:
            shutil.copyfile(self.path, backup)
        except OSError as exc:
            logger.warning("Не удалось сделать бэкап %s: %s", self.path, exc)
            return  # флаг не сбрасываем: попробуем при следующем save
        logger.info("Бэкап исходного файла заметок: %s", backup)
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
                "annotations": [a.to_dict() for a in self._annotations],
            }
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
            tmp_path.replace(self.path)
            return True
        except Exception as exc:  # noqa: BLE001 -- читалку не роняем, но сообщаем
            self.last_save_error = f"{type(exc).__name__}: {exc}"
            logger.warning("Не удалось сохранить заметки в %s: %s", self.path, exc)
            with suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            return False

    # --- доступ -------------------------------------------------------------

    def all(self) -> list[Annotation]:
        return list(self._annotations)

    def list_for_book(self, book_path: str | None) -> list[Annotation]:
        normalized = normalize_book_path(book_path)
        if not normalized:
            return []
        return sort_annotations(
            [
                a
                for a in self._annotations
                if normalize_book_path(a.book_path) == normalized
            ]
        )

    def find_duplicate(
        self, book_path: str | None, chapter_index: int, quote: str
    ) -> Annotation | None:
        """Та же цитата в той же главе этой книги (пути нормализуются)."""
        return find_duplicate(
            self.list_for_book(book_path), chapter_index, quote
        )

    def get(self, annotation_id: str) -> Annotation | None:
        for annotation in self._annotations:
            if annotation.id == annotation_id:
                return annotation
        return None

    def add(self, annotation: Annotation) -> Annotation:
        """Добавить; точный дубль (книга+глава+цитата) не создаётся."""
        if annotation.book_path:
            annotation.book_path = normalize_book_path(annotation.book_path)
        existing = self.find_duplicate(
            annotation.book_path, annotation.chapter_index, annotation.quote
        )
        if existing is not None:
            return existing
        self._annotations.append(annotation)
        self.save()
        return annotation

    def update(self, annotation: Annotation) -> bool:
        for index, existing in enumerate(self._annotations):
            if existing.id == annotation.id:
                self._annotations[index] = annotation
                self.save()
                return True
        return False

    def remove(self, annotation_id: str) -> bool:
        before = len(self._annotations)
        self._annotations = [
            a for a in self._annotations if a.id != annotation_id
        ]
        if len(self._annotations) != before:
            self.save()
            return True
        return False
