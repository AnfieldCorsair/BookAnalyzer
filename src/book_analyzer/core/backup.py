# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Резервная копия библиотеки одним ZIP-архивом: домен и формат (без Qt).

Состав архива (формат 2, «meta_plus», #28):

- ``manifest.json`` — формат/версия/дата экспорта и счётчики;
- ``library.json`` — записи библиотеки (тот же JSON, что у стора);
- ``annotations.json`` — заметки и закладки-выделения;
- ``reading_log.json`` — журнал чтения (сессии);
- ``config_meta.json`` — метаданные конфига: закладки, типографика
  книг, недавние книги, цель чтения, глобальные шрифты;
- ``covers/<имя файла>`` — байты обложек.

Сами файлы книг в архив не входят (как и раньше). Архив формата 1
(без журнала и метаданных) читается по-прежнему.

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
import os
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .annotations import Annotation
from .epub import MAX_COVER_SIZE
from .library import BookRecord, utc_now_iso
from .reading import ReadingSession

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
BACKUP_VERSION = 2  # v2 «meta_plus»: +reading_log.json и config_meta.json (#28)

MANIFEST_NAME = "manifest.json"
LIBRARY_NAME = "library.json"
ANNOTATIONS_NAME = "annotations.json"
READING_LOG_NAME = "reading_log.json"
CONFIG_META_NAME = "config_meta.json"
COVERS_PREFIX = "covers/"

JSON_MEMBER_NAMES = (
    MANIFEST_NAME,
    LIBRARY_NAME,
    ANNOTATIONS_NAME,
    READING_LOG_NAME,
    CONFIG_META_NAME,
)

# Потолок числа записей в архиве: защита от «архивной бомбы» по количеству.
MAX_BACKUP_ENTRIES = 200_000
# Капы распакованного объёма (#28): суммарный JSON и одна запись. Превышение
# суммарного — отказ архива целиком; запись крупнее капа — пропуск со счётчиком.
MAX_BACKUP_JSON_BYTES = 64 * 1024 * 1024
MAX_BACKUP_RECORD_BYTES = 1 * 1024 * 1024
# Кап числа записей по типам: больше — архив целиком не наш.
MAX_BACKUP_BOOKS = 50_000
MAX_BACKUP_ANNOTATIONS = 200_000
MAX_BACKUP_SESSIONS = 50_000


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
    sessions: tuple[ReadingSession, ...] = ()  # журнал чтения (формат 2)
    config_meta: dict | None = None  # метаданные конфига (формат 2)
    skipped_sessions: int = 0
    warnings: tuple[str, ...] = ()  # расхождения манифеста с содержимым (#28)

    def __post_init__(self) -> None:
        if self.covers is None:
            object.__setattr__(self, "covers", {})
        if self.config_meta is None:
            object.__setattr__(self, "config_meta", {})


@dataclass(frozen=True)
class BackupExportSummary:
    """Итог записи архива: куда и сколько данных попало."""

    path: str
    books: int = 0
    annotations: int = 0
    covers: int = 0
    sessions: int = 0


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
    sessions_added: int = 0
    skipped_sessions: int = 0
    warnings: tuple[str, ...] = ()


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
    sessions: Sequence[ReadingSession] = (),
    config_meta: Mapping[str, Any] | None = None,
) -> BackupExportSummary:
    """Записать резервную копию ZIP-ом; ``BackupError`` при отказе записи.

    Запись атомарна (#28): архив сначала пишется во временный файл рядом
    с целью и переезжает ``replace``-ом; при неудаче исходный файл (если
    был) не тронут, а временный убирается.
    """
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
        "sessions": len(sessions),
    }
    tmp_path = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as archive:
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
            archive.writestr(
                READING_LOG_NAME,
                json.dumps(
                    {
                        "version": 1,
                        "sessions": [s.to_dict() for s in sessions],
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
            )
            if config_meta is not None:
                archive.writestr(
                    CONFIG_META_NAME,
                    json.dumps(
                        dict(config_meta), indent=2, ensure_ascii=False
                    ),
                )
            for name, data in clean_covers.items():
                archive.writestr(COVERS_PREFIX + name, data)
        tmp_path.replace(target)
    except (OSError, zipfile.BadZipFile) as exc:
        tmp_path.unlink(missing_ok=True)
        raise BackupError(f"Не удалось записать резервную копию: {exc}") from exc
    return BackupExportSummary(
        path=str(target),
        books=len(books),
        annotations=len(annotations),
        covers=len(clean_covers),
        sessions=len(sessions),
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
        _check_json_total(archive, names)
        manifest = _read_manifest(archive, names)
        books, skipped_books = _read_books(archive, names)
        annotations, skipped_annotations = _read_annotations(
            archive, names
        )
        sessions, skipped_sessions = _read_sessions(archive, names)
        config_meta = _read_config_meta(archive, names)
        covers, skipped_covers = _read_covers(archive)
    warnings = _manifest_count_warnings(
        manifest,
        {
            "books": len(books) + skipped_books,
            "annotations": len(annotations) + skipped_annotations,
            "covers": len(covers) + skipped_covers,
            "sessions": len(sessions) + skipped_sessions,
        },
    )
    return BackupData(
        books=books,
        annotations=annotations,
        covers=covers,
        exported_at=_manifest_text(manifest, "exported_at"),
        app_version=_manifest_text(manifest, "app_version"),
        skipped_books=skipped_books,
        skipped_annotations=skipped_annotations,
        skipped_covers=skipped_covers,
        sessions=sessions,
        config_meta=config_meta,
        skipped_sessions=skipped_sessions,
        warnings=tuple(warnings),
    )


def _check_json_total(archive: zipfile.ZipFile, names: list[str]) -> None:
    """Суммарный распакованный размер JSON-членов против капа (#28)."""
    present = set(names)
    total = 0
    for info in archive.infolist():
        if info.filename in JSON_MEMBER_NAMES and info.filename in present:
            total += info.file_size
            if total > MAX_BACKUP_JSON_BYTES:
                raise BackupError(
                    "Слишком большой общий объём данных в архиве — "
                    "это не резервная копия BookAnalyzer"
                )


def _manifest_count_warnings(
    manifest: dict[str, Any], actual: dict[str, int]
) -> list[str]:
    """Расхождения счётчиков манифеста с фактическим содержимым (#28)."""
    labels = {
        "books": "книг",
        "annotations": "заметок",
        "covers": "обложек",
        "sessions": "сессий чтения",
    }
    warnings: list[str] = []
    for key, count in actual.items():
        claimed = manifest.get(key)
        if isinstance(claimed, bool) or not isinstance(claimed, int):
            continue
        if claimed != count:
            warnings.append(
                f"Манифест обещает {labels.get(key, key)}: {claimed}, "
                f"в архиве фактически: {count}"
            )
    return warnings


def _record_too_big(entry: Any) -> bool:
    """Запись крупнее per-record капа (#28) — пропускаем со счётчиком."""
    try:
        size = len(json.dumps(entry, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        return True
    return size > MAX_BACKUP_RECORD_BYTES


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
    if len(payload["books"]) > MAX_BACKUP_BOOKS:
        raise BackupError(f"{LIBRARY_NAME} в архиве: слишком много записей книг")
    books: list[BookRecord] = []
    skipped = 0
    for entry in payload["books"]:
        if _record_too_big(entry):
            skipped += 1
            continue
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
    if len(payload["annotations"]) > MAX_BACKUP_ANNOTATIONS:
        raise BackupError(
            f"{ANNOTATIONS_NAME} в архиве: слишком много записей заметок"
        )
    annotations: list[Annotation] = []
    skipped = 0
    for entry in payload["annotations"]:
        if _record_too_big(entry):
            skipped += 1
            continue
        try:
            annotations.append(Annotation.from_dict(entry))
        except (TypeError, ValueError):
            skipped += 1
    return tuple(annotations), skipped


def _read_sessions(
    archive: zipfile.ZipFile, names: list[str]
) -> tuple[tuple[ReadingSession, ...], int]:
    """Сессии журнала чтения из reading_log.json архива (формат 2, #28)."""
    if READING_LOG_NAME not in names:
        return (), 0
    payload = _read_entry_json(archive, READING_LOG_NAME)
    if not isinstance(payload, dict) or not isinstance(payload.get("sessions"), list):
        raise BackupError(f"{READING_LOG_NAME} в архиве повреждён и не читается")
    if len(payload["sessions"]) > MAX_BACKUP_SESSIONS:
        raise BackupError(
            f"{READING_LOG_NAME} в архиве: слишком много записей сессий"
        )
    sessions: list[ReadingSession] = []
    skipped = 0
    for entry in payload["sessions"]:
        if _record_too_big(entry):
            skipped += 1
            continue
        try:
            sessions.append(ReadingSession.from_dict(entry))
        except (TypeError, ValueError):
            skipped += 1
    return tuple(sessions), skipped


def _read_config_meta(
    archive: zipfile.ZipFile, names: list[str]
) -> dict[str, Any]:
    """Метаданные конфига из config_meta.json; отсутствие — пустой словарь."""
    if CONFIG_META_NAME not in names:
        return {}
    payload = _read_entry_json(archive, CONFIG_META_NAME)
    if not isinstance(payload, dict):
        raise BackupError(f"{CONFIG_META_NAME} в архиве повреждён и не читается")
    return payload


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
