# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Резервная копия библиотеки одним ZIP-архивом: домен и формат (без Qt).

Состав архива:

- ``manifest.json`` — формат/версия/дата экспорта и счётчики;
- ``library.json`` — записи библиотеки (тот же JSON, что у стора);
- ``annotations.json`` — заметки и закладки-выделения;
- ``covers/<имя файла>`` — байты обложек.

Чтение строгое к рамке (архив не ZIP, нет манифеста, чужая или будущая
версия формата, битый JSON верхнего уровня — ``BackupError``) и
толерантное к содержимому внутри: битые записи книг/заметок и слишком большие
обложки пропускаются со счётчиками в ``BackupData``. Имена обложек при
чтении и записи сводятся к базовому имени файла — выход за пределы
``covers/`` через враждебный архив невозможен по построению.

Слияние с текущей библиотекой (``upsert`` книг, дедупликация заметок)
живёт слоем выше (``ui.main_window``): здесь только архивирование.
"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .annotations import Annotation
from .epub import MAX_COVER_SIZE
from .library import BookRecord, utc_now_iso

__all__ = [
    "BACKUP_FORMAT",
    "BACKUP_VERSION",
    "BackupData",
    "BackupError",
    "BackupExportSummary",
    "BackupImportSummary",
    "read_backup_zip",
    "write_backup_zip",
]

BACKUP_FORMAT = "bookanalyzer-backup"
BACKUP_VERSION = 1

MANIFEST_NAME = "manifest.json"
LIBRARY_NAME = "library.json"
ANNOTATIONS_NAME = "annotations.json"
COVERS_PREFIX = "covers/"

# Потолок числа записей в архиве: защита от «архивной бомбы» по количеству.
MAX_BACKUP_ENTRIES = 200_000


class BackupError(ValueError):
    """Архив не является пригодной резервной копией (или не читается/пишется)."""


@dataclass(frozen=True)
class BackupData:
    """Прочитанная резервная копия: данные и счётчики пропущенного мусора."""

    books: tuple[BookRecord, ...] = ()
    annotations: tuple[Annotation, ...] = ()
    covers: dict[str, bytes] | None = None  # имя файла -> байты
    exported_at: str = ""
    app_version: str = ""
    skipped_books: int = 0
    skipped_annotations: int = 0
    skipped_covers: int = 0

    def __post_init__(self) -> None:
        if self.covers is None:
            object.__setattr__(self, "covers", {})


@dataclass(frozen=True)
class BackupExportSummary:
    """Итог записи архива: куда и сколько данных попало."""

    path: str
    books: int = 0
    annotations: int = 0
    covers: int = 0


@dataclass(frozen=True)
class BackupImportSummary:
    """Итог слияния резервной копии с текущей библиотекой."""

    books_added: int = 0
    books_updated: int = 0
    annotations_added: int = 0
    covers_written: int = 0
    skipped_books: int = 0
    skipped_annotations: int = 0
    skipped_covers: int = 0


def _cover_name(name: str) -> str:
    """Базовое имя обложки из имени записи архива (без каталогов и обходов)."""
    return PurePosixPath(str(name).replace("\\", "/")).name


def write_backup_zip(
    path: str | Path,
    books: Sequence[BookRecord],
    annotations: Sequence[Annotation],
    covers: Mapping[str, bytes],
    *,
    exported_at: str | None = None,
    app_version: str = "",
) -> BackupExportSummary:
    """Записать резервную копию ZIP-ом; ``BackupError`` при отказе записи."""
    target = Path(path)
    # Имена обложек сводим к базовым ещё на записи: в архив не попадает
    # ничего похожего на путь, а дубли после сведения перезаписываются.
    clean_covers: dict[str, bytes] = {}
    for name, data in covers.items():
        clean = _cover_name(name)
        if clean and data:
            clean_covers[clean] = data
    manifest = {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "app_version": app_version,
        "exported_at": exported_at or utc_now_iso(),
        "books": len(books),
        "annotations": len(annotations),
        "covers": len(clean_covers),
    }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                MANIFEST_NAME, json.dumps(manifest, indent=2, ensure_ascii=False)
            )
            archive.writestr(
                LIBRARY_NAME,
                json.dumps(
                    {"version": 1, "books": [b.to_dict() for b in books]},
                    indent=2,
                    ensure_ascii=False,
                ),
            )
            archive.writestr(
                ANNOTATIONS_NAME,
                json.dumps(
                    {
                        "version": 1,
                        "annotations": [a.to_dict() for a in annotations],
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
            )
            for name, data in clean_covers.items():
                archive.writestr(COVERS_PREFIX + name, data)
    except (OSError, zipfile.BadZipFile) as exc:
        raise BackupError(f"Не удалось записать резервную копию: {exc}") from exc
    return BackupExportSummary(
        path=str(target),
        books=len(books),
        annotations=len(annotations),
        covers=len(clean_covers),
    )


def read_backup_zip(path: str | Path) -> BackupData:
    """Прочитать резервную копию; ``BackupError`` на непригодном архиве."""
    try:
        archive = zipfile.ZipFile(path)
    except FileNotFoundError as exc:
        raise BackupError(f"Файл резервной копии не найден: {path}") from exc
    except zipfile.BadZipFile as exc:
        raise BackupError("Файл не является ZIP-архивом резервной копии") from exc
    except OSError as exc:
        raise BackupError(f"Не удалось открыть резервную копию: {exc}") from exc
    with archive:
        names = archive.namelist()
        if len(names) > MAX_BACKUP_ENTRIES:
            raise BackupError("В архиве слишком много файлов — это не резервная копия")
        manifest = _read_manifest(archive, names)
        books, skipped_books = _read_books(archive, names)
        annotations, skipped_annotations = _read_annotations(
            archive, names
        )
        covers, skipped_covers = _read_covers(archive)
    return BackupData(
        books=books,
        annotations=annotations,
        covers=covers,
        exported_at=_manifest_text(manifest, "exported_at"),
        app_version=_manifest_text(manifest, "app_version"),
        skipped_books=skipped_books,
        skipped_annotations=skipped_annotations,
        skipped_covers=skipped_covers,
    )


def _manifest_text(manifest: dict[str, Any], key: str) -> str:
    value = manifest.get(key)
    return value if isinstance(value, str) else ""


def _read_entry_json(
    archive: zipfile.ZipFile, name: str
) -> Any:
    """JSON-запись архива; ``BackupError``, если запись битая/нечитаемая."""
    try:
        raw = archive.read(name)
    except (RuntimeError, NotImplementedError, zipfile.BadZipFile) as exc:
        raise BackupError(f"Не удалось прочитать {name} в архиве: {exc}") from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackupError(f"{name} в архиве повреждён и не читается") from exc


def _read_manifest(archive: zipfile.ZipFile, names: list[str]) -> dict[str, Any]:
    """Проверить манифест: свой формат и поддерживаемая версия — иначе отказ."""
    if MANIFEST_NAME not in names:
        raise BackupError(
            "В архиве нет manifest.json — это не резервная копия BookAnalyzer"
        )
    data = _read_entry_json(archive, MANIFEST_NAME)
    if not isinstance(data, dict):
        raise BackupError("manifest.json в архиве повреждён и не читается")
    if data.get("format") != BACKUP_FORMAT:
        raise BackupError("Это не резервная копия BookAnalyzer")
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise BackupError("manifest.json без версии формата резервной копии")
    if version > BACKUP_VERSION:
        raise BackupError(
            f"Резервная копия формата {version} создана более новой версией "
            f"приложения, поддерживается {BACKUP_VERSION} — обновите BookAnalyzer"
        )
    return data


def _read_books(
    archive: zipfile.ZipFile, names: list[str]
) -> tuple[tuple[BookRecord, ...], int]:
    """Книги из library.json архива; битые записи пропускаем со счётчиком."""
    if LIBRARY_NAME not in names:
        return (), 0
    payload = _read_entry_json(archive, LIBRARY_NAME)
    if not isinstance(payload, dict) or not isinstance(payload.get("books"), list):
        raise BackupError(f"{LIBRARY_NAME} в архиве повреждён и не читается")
    books: list[BookRecord] = []
    skipped = 0
    for entry in payload["books"]:
        try:
            books.append(BookRecord.from_dict(entry))
        except (TypeError, ValueError):
            skipped += 1
    return tuple(books), skipped


def _read_annotations(
    archive: zipfile.ZipFile, names: list[str]
) -> tuple[tuple[Annotation, ...], int]:
    """Заметки из annotations.json архива; битые записи пропускаем со счётчиком."""
    if ANNOTATIONS_NAME not in names:
        return (), 0
    payload = _read_entry_json(archive, ANNOTATIONS_NAME)
    if not isinstance(payload, dict) or not isinstance(
        payload.get("annotations"), list
    ):
        raise BackupError(f"{ANNOTATIONS_NAME} в архиве повреждён и не читается")
    annotations: list[Annotation] = []
    skipped = 0
    for entry in payload["annotations"]:
        try:
            annotations.append(Annotation.from_dict(entry))
        except (TypeError, ValueError):
            skipped += 1
    return tuple(annotations), skipped


def _read_covers(
    archive: zipfile.ZipFile,
) -> tuple[dict[str, bytes], int]:
    """Байты обложек из ``covers/``; лишнее и oversized — пропускаем."""
    covers: dict[str, bytes] = {}
    skipped = 0
    for info in archive.infolist():
        if info.is_dir() or not info.filename.startswith(COVERS_PREFIX):
            continue
        name = _cover_name(info.filename)
        if not name or name in {".", ".."}:
            skipped += 1
            continue
        if info.file_size > MAX_COVER_SIZE:
            skipped += 1
            continue
        try:
            data = archive.read(info.filename)
        except (RuntimeError, NotImplementedError, zipfile.BadZipFile) as exc:
            raise BackupError(
                f"Не удалось прочитать обложку {name} в архиве: {exc}"
            ) from exc
        if not data or len(data) > MAX_COVER_SIZE:
            skipped += 1
            continue
        covers[name] = data
    return covers, skipped
