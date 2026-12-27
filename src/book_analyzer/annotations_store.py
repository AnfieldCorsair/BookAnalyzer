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
import os
import shutil
import sys
from collections.abc import Callable
from contextlib import suppress
from functools import cache
from pathlib import Path
from typing import Any, ClassVar

from book_analyzer.core.annotations import (
    Annotation,
    find_duplicate,
    now_iso,
    sort_annotations,
)

STORE_VERSION = 1

# Журнал отмен: стек операций с обратными данными в отдельном файле рядом
# с заметками — многоуровневая отмена переживает перезапуск приложения.
UNDO_JOURNAL_VERSION = 1
MAX_UNDO_ENTRIES = 200

logger = logging.getLogger(__name__)


def normalize_book_path(path: str | Path | None) -> str:
    """Канонический вид пути книги для сравнения/хранения.

    Один и тот же файл, заданный относительным и абсолютным путём, должен
    давать один набор заметок. ``book_id`` по хэшу содержимого — следующий
    шаг (нужен порту, где десктопный путь не имеет смысла); пока — resolve.

    Результат кэшируется по строке пути: ``Path.resolve()`` ходит в файловую
    систему, а функция вызывается тысячами раз за перерисовку библиотеки;
    смена цели симлинка посреди сессии при этом не подхватывается — для
    путей книг это приемлемо.
    """
    if path is None:
        return ""
    text = str(path).strip()
    if not text:
        return ""
    return _normalize_book_path_cached(text)


@cache
def _normalize_book_path_cached(text: str) -> str:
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

    def __init__(self, path: str | Path, journal_path: str | Path | None = None) -> None:
        self.path = Path(path)
        # Путь журнала отмен задаёт вызывающий (рядом с annotations.json);
        # без него отмена работает только в памяти этой сессии.
        self.journal_path = Path(journal_path) if journal_path is not None else None
        self._annotations: list[Annotation] = []
        self.last_save_error: str | None = None
        self._needs_backup = False
        self._undo_stack: list[dict[str, Any]] = []
        self._redo_stack: list[dict[str, Any]] = []
        self.load()
        self._load_journal()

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
            logger.warning("Пропущено битых записей заметок в %s: %d", self.path, skipped)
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

    # Цепочка миграций формата: ключ — версия, с которой мигрируем.
    # Появятся шаги вида ``1: _migrate_v1_to_v2`` вместе с версией 2;
    # пока шагов нет, потому что версий старше текущей тоже нет.
    _MIGRATION_STEPS: ClassVar[dict[int, Callable[[dict[str, Any]], dict[str, Any]]]] = {}

    def _migrate(self, data: dict[str, Any]) -> dict[str, Any] | None:
        """Проверка версии и миграции формата стора цепочкой шагов.

        Версия выше текущей (напр. файл от будущего приложения) молча как
        текущая не читается — возвращаем ``None``; оригинал при этом
        сохраняется бэкапом (``.bak``) перед любой перезаписью, а не
        стирается молча. Версии ниже текущей идут по ``_MIGRATION_STEPS``;
        отсутствующий шаг — тоже отказ с логом, а не угадывание формата.
        """
        version = data.get("version")
        # Файл без поля version (доформатный/ручной) читаем как текущий формат.
        if version is None:
            version = STORE_VERSION
        if isinstance(version, bool) or not isinstance(version, int):
            logger.warning(
                "Неподдерживаемая версия файла заметок %r в %s — не загружаю",
                version,
                self.path,
            )
            return None
        if version > STORE_VERSION:
            logger.warning(
                "Файл заметок версии %d новее поддерживаемой %d в %s — не загружаю",
                version,
                STORE_VERSION,
                self.path,
            )
            return None
        current = data
        while version < STORE_VERSION:
            step = self._MIGRATION_STEPS.get(version)
            if step is None:
                logger.warning(
                    "Нет миграции формата заметок с версии %d в %s — не загружаю",
                    version,
                    self.path,
                )
                return None
            current = step(current)
            version += 1
        return current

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
        tmp_path = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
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

    # --- журнал отмен ---------------------------------------------------------

    def _load_journal(self) -> None:
        """Загрузить стек отмен; битый журнал — просто пустой стек (не критично)."""
        self._undo_stack = []
        if self.journal_path is None or not self.journal_path.exists():
            return
        try:
            with self.journal_path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:  # noqa: BLE001 -- журнал вспомогательный, не роняем стор
            logger.warning("Журнал отмен %s бит — начинаем с пустого стека", self.journal_path)
            return
        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            logger.warning("Журнал отмен %s без списка entries — пустой стек", self.journal_path)
            return
        version = data.get("version")
        if version is None:
            version = UNDO_JOURNAL_VERSION  # без версии — как текущий формат
        if (
            isinstance(version, bool)
            or not isinstance(version, int)
            or version > UNDO_JOURNAL_VERSION
        ):
            logger.warning(
                "Журнал отмен %s неподдерживаемой версии %r — пустой стек",
                self.journal_path,
                version,
            )
            return
        for entry in data["entries"]:
            if self._entry_annotation(entry, "annotation") is not None and entry.get("op") in {
                "add",
                "delete",
                "update",
            }:
                self._undo_stack.append(entry)
        if len(self._undo_stack) > MAX_UNDO_ENTRIES:
            self._undo_stack = self._undo_stack[-MAX_UNDO_ENTRIES:]

    def _save_journal(self) -> None:
        """Стек отмен — на диск (временный файл + replace); ошибки только в лог."""
        if self.journal_path is None:
            return
        tmp_path = self.journal_path.with_name(f"{self.journal_path.name}.{os.getpid()}.tmp")
        try:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"version": UNDO_JOURNAL_VERSION, "entries": self._undo_stack}
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
            tmp_path.replace(self.journal_path)
        except OSError as exc:
            logger.warning("Не удалось сохранить журнал отмен в %s: %s", self.journal_path, exc)
            with suppress(OSError):
                tmp_path.unlink(missing_ok=True)

    @staticmethod
    def _entry_annotation(entry: Any, key: str) -> Annotation | None:
        if not isinstance(entry, dict) or not isinstance(entry.get(key), dict):
            return None
        try:
            return Annotation.from_dict(entry[key])
        except (TypeError, ValueError):
            return None

    def _record_undo(
        self, op: str, annotation: Annotation, previous: Annotation | None = None
    ) -> None:
        """Зафиксировать операцию в стеке отмен; новая операция сбрасывает redo."""
        self._redo_stack.clear()
        self._undo_stack.append(
            {
                "op": op,
                "annotation": annotation.to_dict(),
                "previous": previous.to_dict() if previous is not None else None,
                "ts": now_iso(),
            }
        )
        if len(self._undo_stack) > MAX_UNDO_ENTRIES:
            del self._undo_stack[: len(self._undo_stack) - MAX_UNDO_ENTRIES]
        self._save_journal()

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def _apply_journal_entry(self, entry: dict[str, Any], *, forward: bool) -> Annotation | None:
        """Применить запись журнала вперёд (redo) или наоборот (undo)."""
        op = entry.get("op")
        if op == "update":
            target = self._entry_annotation(entry, "annotation" if forward else "previous")
            if target is None:
                return None
            for index, existing in enumerate(self._annotations):
                if existing.id == target.id:
                    self._annotations[index] = target
                    break
            return target
        annotation = self._entry_annotation(entry, "annotation")
        if annotation is None:
            return None
        # add вперёд = вставить, назад = убрать; delete — наоборот.
        should_insert = (op == "add" and forward) or (op == "delete" and not forward)
        if should_insert:
            if self.get(annotation.id) is None:
                self._annotations.append(annotation)
        else:
            self._annotations = [a for a in self._annotations if a.id != annotation.id]
        return annotation

    def undo(self) -> Annotation | None:
        """Отменить последнюю операцию; вернуть затронутую аннотацию или None."""
        if not self._undo_stack:
            return None
        entry = self._undo_stack.pop()
        affected = self._apply_journal_entry(entry, forward=False)
        self._redo_stack.append(entry)
        self.save()
        self._save_journal()
        return affected

    def redo(self) -> Annotation | None:
        """Повторить отменённую операцию; вернуть затронутую аннотацию или None."""
        if not self._redo_stack:
            return None
        entry = self._redo_stack.pop()
        affected = self._apply_journal_entry(entry, forward=True)
        self._undo_stack.append(entry)
        self.save()
        self._save_journal()
        return affected

    # --- доступ -------------------------------------------------------------

    def all(self) -> list[Annotation]:
        return list(self._annotations)

    def list_for_book(
        self, book_path: str | None = None, book_id: str | None = None
    ) -> list[Annotation]:
        """Заметки книги: совпадение по ``book_id`` ИЛИ по нормализованному пути.

        Легаси-записи без ``book_id`` находятся по пути и тут же
        мигрируют в памяти (следующая запись стора проставит id на диск).
        Записи с ``book_id``, но другим путём (книга переименована),
        находятся по id.
        """
        normalized = normalize_book_path(book_path)
        if not normalized and not book_id:
            return []
        matched: list[Annotation] = []
        for annotation in self._annotations:
            by_id = bool(book_id) and annotation.book_id == book_id
            by_path = bool(normalized) and (normalize_book_path(annotation.book_path) == normalized)
            if by_id or by_path:
                if book_id and not annotation.book_id:
                    annotation.book_id = book_id  # миграция легаси-записи
                matched.append(annotation)
        return sort_annotations(matched)

    def find_duplicate(
        self,
        book_path: str | None,
        chapter_index: int,
        quote: str,
        book_id: str | None = None,
    ) -> Annotation | None:
        """Та же цитата в той же главе этой книги (пути нормализуются)."""
        return find_duplicate(self.list_for_book(book_path, book_id), chapter_index, quote)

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
            annotation.book_path,
            annotation.chapter_index,
            annotation.quote,
            annotation.book_id or None,
        )
        if existing is not None:
            return existing
        self._annotations.append(annotation)
        self._record_undo("add", annotation)
        self.save()
        return annotation

    def add_many(self, annotations: list[Annotation]) -> int:
        """Слить внешние заметки (импорт резервной копии); вернуть число добавленных.

        Пропускаются заметки с уже известным ``id`` и точные дубли
        (книга+глава+цитата, как в ``add``): повторный импорт того же
        архива ничего не плодит. Стор пишется на диск один раз.
        """
        added = 0
        for annotation in annotations:
            if annotation.book_path:
                annotation.book_path = normalize_book_path(annotation.book_path)
            if annotation.id and self.get(annotation.id) is not None:
                continue
            existing = self.find_duplicate(
                annotation.book_path,
                annotation.chapter_index,
                annotation.quote,
                annotation.book_id or None,
            )
            if existing is not None:
                continue
            self._annotations.append(annotation)
            added += 1
        if added:
            # Массовый импорт в журнал отмен не пишется (это не действие
            # в панели заметок) — но redo-стек он инвалидирует.
            self._redo_stack.clear()
            self.save()
        return added

    def update(self, annotation: Annotation) -> bool:
        for index, existing in enumerate(self._annotations):
            if existing.id == annotation.id:
                # Снимок прежнего состояния — копия: вызывающий мог
                # мутировать объект до вызова (touch в читалке правим
                # на копии, но страхуемся здесь).
                previous = Annotation.from_dict(existing.to_dict())
                self._annotations[index] = annotation
                self._record_undo("update", annotation, previous)
                self.save()
                return True
        return False

    def remove(self, annotation_id: str) -> bool:
        removed = self.get(annotation_id)
        before = len(self._annotations)
        self._annotations = [a for a in self._annotations if a.id != annotation_id]
        if len(self._annotations) != before:
            if removed is not None:
                self._record_undo("delete", removed)
            self.save()
            return True
        return False
