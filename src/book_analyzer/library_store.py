# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Стор библиотеки книг: версионированный JSON + файлы обложек.

Формат файла — ``{"version": 1, "books": [BookRecord-as-dict, ...]}``,
лежит рядом с ``config.json`` (путь задаёт ``ConfigManager.library_path``).
Поведение повторяет ``AnnotationStore``: битый файл или отдельные битые
записи не роняют приложение, перед перезаписью неполностью загруженного
файла рядом остаётся ``library.json.bak``, ошибки записи возвращаются
``save() -> bool`` + ``last_save_error``. Обложки — отдельные файлы в
папке ``covers/`` рядом со стором; в записи хранится только имя файла.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar

from book_analyzer.annotations_store import normalize_book_path
from book_analyzer.core.epub import MAX_COVER_SIZE
from book_analyzer.core.library import (
    COVER_MEDIA_EXTENSIONS,
    BookRecord,
    sort_records,
    utc_now_iso,
)

logger = logging.getLogger(__name__)

STORE_VERSION = 1


class LibraryStore:
    """JSON-стор библиотеки; путь файла и папку обложек задаёт вызывающий."""

    def __init__(self, path: str | Path, covers_dir: str | Path | None = None) -> None:
        self.path = Path(path)
        self.covers_dir = (
            Path(covers_dir) if covers_dir is not None else self.path.parent / "covers"
        )
        self._books: dict[str, BookRecord] = {}
        self.last_save_error: str | None = None
        self._needs_backup = False
        self.load()

    # --- загрузка -----------------------------------------------------------

    def load(self) -> None:
        self._books = {}
        self._needs_backup = False
        if not self.path.exists():
            return
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:  # noqa: BLE001 -- как ConfigManager: не роняем приложение
            logger.warning("Файл библиотеки %s бит — начинаем с пустого списка", self.path)
            self._needs_backup = True
            return
        entries = self._payload_books(data)
        if entries is None:
            return
        skipped = 0
        for entry in entries:
            if not isinstance(entry, dict):
                skipped += 1
                continue
            try:
                record = BookRecord.from_dict(entry)
            except (TypeError, ValueError) as exc:
                skipped += 1
                logger.warning("Пропускаю битую запись библиотеки в %s: %s", self.path, exc)
                continue
            self._books[record.book_id] = replace(
                record, path=normalize_book_path(record.path) or record.path
            )
        if skipped:
            logger.warning(
                "Пропущено битых записей библиотеки в %s: %d", self.path, skipped
            )
            self._needs_backup = True

    def _payload_books(self, data: Any) -> list[Any] | None:
        """Список записей или ``None``, если файл целиком неприемлем."""
        if not isinstance(data, dict):
            logger.warning("Файл библиотеки %s не словарь — игнорируем", self.path)
            self._needs_backup = True
            return None
        migrated = self._migrate(data)
        if migrated is None:
            self._needs_backup = True
            return None
        raw = migrated.get("books")
        if not isinstance(raw, list):
            logger.warning("Файл библиотеки %s без списка books — игнорируем", self.path)
            self._needs_backup = True
            return None
        return raw

    # Цепочка миграций формата: ключ — версия, с которой мигрируем.
    # Появятся шаги вида ``1: _migrate_v1_to_v2`` вместе с версией 2;
    # пока шагов нет, потому что версий старше текущей тоже нет.
    _MIGRATION_STEPS: ClassVar[dict[int, Callable[[dict[str, Any]], dict[str, Any]]]] = {}

    def _migrate(self, data: dict[str, Any]) -> dict[str, Any] | None:
        """Проверка версии и миграции формата цепочкой шагов (как у заметок).

        Версия выше текущей молча как текущая не читается: возвращаем
        ``None``, оригинал при этом уйдёт в ``.bak`` перед перезаписью.
        """
        version = data.get("version")
        # Файл без поля version (доформатный/ручной) читаем как текущий формат.
        if version is None:
            version = STORE_VERSION
        if isinstance(version, bool) or not isinstance(version, int):
            logger.warning(
                "Неподдерживаемая версия файла библиотеки %r в %s — не загружаю",
                version,
                self.path,
            )
            return None
        if version > STORE_VERSION:
            logger.warning(
                "Файл библиотеки версии %d новее поддерживаемой %d в %s — не загружаю",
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
                    "Нет миграции формата библиотеки с версии %d в %s — не загружаю",
                    version,
                    self.path,
                )
                return None
            current = step(current)
            version += 1
        return current

    def _backup_before_overwrite(self) -> None:
        """Один раз перед перезаписью неполностью загруженного файла — ``.bak`` рядом."""
        if not self._needs_backup or not self.path.exists():
            return
        backup = self.path.with_name(self.path.name + ".bak")
        try:
            shutil.copyfile(self.path, backup)
        except OSError as exc:
            logger.warning("Не удалось сделать бэкап %s: %s", self.path, exc)
            return  # флаг не сбрасываем: попробуем при следующем save
        logger.info("Бэкап исходного файла библиотеки: %s", backup)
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
                "books": [record.to_dict() for record in self._books.values()],
            }
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
            tmp_path.replace(self.path)
            return True
        except Exception as exc:  # noqa: BLE001 -- приложение не роняем, но сообщаем
            self.last_save_error = f"{type(exc).__name__}: {exc}"
            logger.warning("Не удалось сохранить библиотеку в %s: %s", self.path, exc)
            with suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            return False

    # --- обложки ------------------------------------------------------------

    def cover_path(self, record: BookRecord) -> Path | None:
        """Полный путь к файлу обложки записи, если он есть на диске."""
        if not record.cover:
            return None
        candidate = self.covers_dir / Path(record.cover).name
        return candidate if candidate.is_file() else None

    def custom_cover_path(self, record: BookRecord) -> Path | None:
        """Полный путь к файлу пользовательской обложки, если она есть."""
        if not record.custom_cover:
            return None
        candidate = self.covers_dir / Path(record.custom_cover).name
        return candidate if candidate.is_file() else None

    def _write_cover(self, book_id: str, cover_data: tuple[bytes, str]) -> str:
        """Записать обложку в covers/; вернуть имя файла или "" при отказе."""
        data, media_type = cover_data
        extension = COVER_MEDIA_EXTENSIONS.get(media_type.lower())
        if extension is None or not data or len(data) > MAX_COVER_SIZE:
            return ""
        filename = f"{book_id}{extension}"
        try:
            self.covers_dir.mkdir(parents=True, exist_ok=True)
            (self.covers_dir / filename).write_bytes(data)
        except OSError as exc:
            logger.warning("Не удалось записать обложку %s: %s", filename, exc)
            return ""
        return filename

    def write_cover_file(self, filename: str, data: bytes) -> bool:
        """Записать файл обложки извне (импорт резервной копии) в ``covers/``.

        Имя сводится к базовому (без каталогов), пустые и oversized байты
        отклоняются; ``False`` + лог при отказе — вызывающий считает итог.
        """
        name = Path(filename).name
        if not name or not data or len(data) > MAX_COVER_SIZE:
            return False
        try:
            self.covers_dir.mkdir(parents=True, exist_ok=True)
            (self.covers_dir / name).write_bytes(data)
        except OSError as exc:
            logger.warning("Не удалось записать обложку %s: %s", name, exc)
            return False
        return True

    def _delete_cover_file(self, filename: str) -> None:
        if not filename:
            return
        with suppress(OSError):
            (self.covers_dir / Path(filename).name).unlink(missing_ok=True)

    # --- доступ -------------------------------------------------------------

    def list_books(self, order: str = "recent") -> list[BookRecord]:
        """Все записи в порядке сортировки (недавние — свежие первыми)."""
        return sort_records(list(self._books.values()), order)

    def get(self, book_id: str) -> BookRecord | None:
        return self._books.get(book_id)

    def find_by_path(self, path: str | Path | None) -> BookRecord | None:
        """Запись по нормализованному пути файла (для сидирования из недавних)."""
        normalized = normalize_book_path(path)
        if not normalized:
            return None
        for record in self._books.values():
            if normalize_book_path(record.path) == normalized:
                return record
        return None

    def upsert(
        self,
        record: BookRecord,
        cover_data: tuple[bytes, str] | None = None,
        *,
        save: bool = True,
        now: str | None = None,
    ) -> BookRecord:
        """Вставить/обновить книгу по ``book_id`` и вернуть сохранённую запись.

        Дубли по пути (файл изменился — новый хэш по тому же пути) заменяются,
        а не плодят две карточки. Обложка: новые байты перезаписывают файл;
        без байтов прежняя обложка сохраняется.
        """
        if not record.book_id:
            return record
        # Явный момент вызывающего (сидирование недавних сохраняет их
        # порядок штампами) важнее «сейчас»; иначе — штамп самой записи.
        moment = now or record.last_opened_at or utc_now_iso()
        previous = self._books.get(record.book_id)
        if previous is None:
            by_path = self.find_by_path(record.path)
            previous = by_path
            if by_path is not None:
                self._books.pop(by_path.book_id, None)
        cover_name = record.cover
        if (
            cover_data is None
            and not cover_name
            and previous is not None
            and previous.book_id == record.book_id
        ):
            # Повторное открытие той же книги без байтов обложки не должно
            # стирать уже сохранённую обложку.
            cover_name = previous.cover
        if cover_data is not None:
            written = self._write_cover(record.book_id, cover_data)
            if written:
                if previous is not None and previous.cover and previous.cover != written:
                    self._delete_cover_file(previous.cover)
                cover_name = written
            else:
                cover_name = previous.cover if previous is not None else ""
        # Коллекция — пользовательская метка: обычное открытие книги (record
        # без коллекции) её не сбрасывает, снять можно только явно
        # через set_collection. Та же защита, что и у обложки выше.
        collection_name = record.collection
        if (
            not collection_name
            and previous is not None
            and previous.book_id == record.book_id
        ):
            collection_name = previous.collection
        # Пользовательские название/автор/обложка (диалог свойств, #56) —
        # та же защита: свежевыведенные из файла значения их не затирают.
        # При смене хэша книги (previous найден по пути) оверрайды не
        # переносятся — как и коллекция, они привязаны к содержимому.
        same_book = previous is not None and previous.book_id == record.book_id
        custom_title = record.custom_title or (previous.custom_title if same_book else "")
        custom_author = record.custom_author or (previous.custom_author if same_book else "")
        custom_cover = record.custom_cover or (previous.custom_cover if same_book else "")
        merged = replace(
            record,
            cover=cover_name,
            collection=collection_name,
            custom_title=custom_title,
            custom_author=custom_author,
            custom_cover=custom_cover,
            added_at=previous.added_at if previous is not None and previous.added_at else record.added_at or moment,
            last_opened_at=moment,
        )
        merged = replace(merged, path=normalize_book_path(merged.path) or merged.path)
        self._books[merged.book_id] = merged
        if save:
            self.save()
        return merged

    def remove(self, book_id: str) -> bool:
        """Убрать книгу из библиотеки (файл книги на диске не трогаем)."""
        record = self._books.pop(book_id, None)
        if record is None:
            return False
        if record.cover:
            self._delete_cover_file(record.cover)
        if record.custom_cover:
            self._delete_cover_file(record.custom_cover)
        self.save()
        return True

    def update_path(self, book_id: str, new_path: str) -> BookRecord | None:
        """Перепривязать запись на новый путь файла (книга переехала).

        Только путь: ``book_id``, обложка, коллекция и метаданные
        сохраняются — закладки/аннотации ключами не затронуты.
        """
        record = self._books.get(book_id)
        if record is None:
            return None
        updated = replace(
            record, path=normalize_book_path(new_path) or new_path
        )
        self._books[book_id] = updated
        self.save()
        return updated

    def set_collection(self, book_id: str, collection: str) -> BookRecord | None:
        """Назначить/снять коллекцию книги (пустая строка — без коллекции)."""
        record = self._books.get(book_id)
        if record is None:
            return None
        updated = replace(record, collection=collection.strip())
        self._books[book_id] = updated
        self.save()
        return updated

    def set_collection_many(
        self, book_ids: Iterable[str], collection: str
    ) -> int:
        """Назначить коллекцию сразу нескольким книгам (один сейв, пакетно)."""
        target = collection.strip()
        changed = 0
        for book_id in book_ids:
            record = self._books.get(book_id)
            if record is None or record.collection == target:
                continue
            self._books[book_id] = replace(record, collection=target)
            changed += 1
        if changed:
            self.save()
        return changed

    def _rewrite_collection(
        self, predicate: Callable[[BookRecord], bool], target: str
    ) -> int:
        changed = 0
        for book_id, record in list(self._books.items()):
            if predicate(record) and record.collection != target:
                self._books[book_id] = replace(record, collection=target)
                changed += 1
        if changed:
            self.save()
        return changed

    def rename_collection(self, old: str, new: str) -> int:
        """Переименовать коллекцию у всех её книг; вернуть число книг."""
        source = old.strip()
        if not source:
            return 0
        return self._rewrite_collection(
            lambda record: record.collection == source, new.strip()
        )

    def merge_collection(self, source: str, target: str) -> int:
        """Слить коллекцию ``source`` в ``target`` (книги source → target)."""
        return self.rename_collection(source, target)

    def delete_collection(self, name: str) -> int:
        """Удалить коллекцию: книги остаются в библиотеке без коллекции."""
        return self.rename_collection(name, "")

    def collections(self) -> list[str]:
        """Непустые названия коллекций библиотеки по алфавиту."""
        return sorted(
            {r.collection for r in self._books.values() if r.collection},
            key=str.casefold,
        )

    # --- пользовательские метаданные (диалог свойств книги, #56) ----------

    def set_custom_title(self, book_id: str, title: str) -> BookRecord | None:
        """Своё название карточки; пустое — снова выведенное из файла."""
        record = self._books.get(book_id)
        if record is None:
            return None
        updated = replace(record, custom_title=title.strip())
        self._books[book_id] = updated
        self.save()
        return updated

    def set_custom_author(self, book_id: str, author: str) -> BookRecord | None:
        """Свой автор карточки; пустой — снова выведенный из файла."""
        record = self._books.get(book_id)
        if record is None:
            return None
        updated = replace(record, custom_author=author.strip())
        self._books[book_id] = updated
        self.save()
        return updated

    def set_custom_cover(
        self, book_id: str, data: bytes, extension: str
    ) -> BookRecord | None:
        """Своя обложка из файла пользователя: ``<book_id>-custom<ext>``.

        Расширение нормализуется (``.jpeg`` → ``.jpg``) и проверяется по
        тем же типам, что и встроенные обложки; пустые/oversized данные и
        неизвестное расширение — ``None`` без изменения записи.
        """
        record = self._books.get(book_id)
        if record is None or not data or len(data) > MAX_COVER_SIZE:
            return None
        ext = extension.strip().lower()
        if not ext.startswith("."):
            ext = "." + ext
        if ext == ".jpeg":
            ext = ".jpg"
        if ext not in set(COVER_MEDIA_EXTENSIONS.values()):
            return None
        filename = f"{book_id}-custom{ext}"
        try:
            self.covers_dir.mkdir(parents=True, exist_ok=True)
            (self.covers_dir / filename).write_bytes(data)
        except OSError as exc:
            logger.warning("Не удалось записать обложку %s: %s", filename, exc)
            return None
        if record.custom_cover and record.custom_cover != filename:
            self._delete_cover_file(record.custom_cover)
        updated = replace(record, custom_cover=filename)
        self._books[book_id] = updated
        self.save()
        return updated

    def clear_custom_cover(self, book_id: str) -> BookRecord | None:
        """Убрать свою обложку (покажем встроенную или генерированную)."""
        record = self._books.get(book_id)
        if record is None:
            return None
        if record.custom_cover:
            self._delete_cover_file(record.custom_cover)
        updated = replace(record, custom_cover="")
        self._books[book_id] = updated
        self.save()
        return updated

    def touch(self, book_id: str, *, save: bool = True) -> BookRecord | None:
        """Отметить книгу только что открытой (без изменения метаданных)."""
        record = self._books.get(book_id)
        if record is None:
            return None
        updated = record.touched(utc_now_iso())
        self._books[book_id] = updated
        if save:
            self.save()
        return updated
