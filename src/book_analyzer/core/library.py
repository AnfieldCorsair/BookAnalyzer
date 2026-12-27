# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Библиотека книг: запись каталога и чистая логика поверх неё (без Qt/ФС).

Запись идентифицируется ``book_id`` — хэшем содержимого файла (см.
``text_io.book_id_for_bytes``): переименование или перенос книги не
создаёт дубль, а меняет её путь. Обложки хранятся отдельными файлами
рядом с ``library.json`` (имя файла — поле ``cover``); их записью и
чтением JSON занимается ``library_store`` на платформенном слое,
здесь — только домен и сериализация (тот же JSON-формат будет
спецификацией для будущего Android-порта).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from .text_io import book_id_for_path

__all__ = [
    "BOOK_SUFFIXES",
    "BookRecord",
    "ImportSummary",
    "build_record",
    "find_file_by_book_id",
    "guess_title",
    "iter_book_files",
    "sort_records",
    "title_from_filename",
    "utc_now_iso",
]

# Файлы книг, которые умеет импорт папкой и библиотека в целом.
# .fb2.zip ловится отдельно по полному имени (suffix у него .zip).
BOOK_SUFFIXES = {
    ".txt",
    ".epub",
    ".fb2",
    ".md",
    ".html",
    ".htm",
    ".docx",
    ".odt",
    ".rtf",
}

_CHAPTER_MARKER_RE = re.compile(
    r"^\s*(глава|часть|книга|раздел|chapter|part)\s+[\w.\-]{1,16}\s*$",
    re.IGNORECASE,
)

# Media-types обложек, которые умеет показать QPixmap (без QtSvg).
COVER_MEDIA_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
}

SORT_ORDERS = ("recent", "title", "author")


def utc_now_iso(when: datetime | None = None) -> str:
    """ISO-таймстамп UTC «сейчас» (или переданного момента)."""
    moment = when or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class BookRecord:
    """Одна книга в библиотеке (метаданные, без текста)."""

    book_id: str
    path: str
    title: str
    author: str = ""
    format: str = "txt"  # "txt" | "epub" | "fb2" | "md" | "html" | "docx" | "odt" | "rtf"
    chapters: int = 0
    words: int = 0
    size_bytes: int = 0
    cover: str = ""  # имя файла обложки в папке covers/, пусто — нет обложки
    collection: str = ""  # пользовательская коллекция (полка), пусто — без неё
    # Пользовательские правки метаданных (диалог свойств книги): пустое
    # значение — брать выведенное из файла книги (title/author/cover).
    custom_title: str = ""
    custom_author: str = ""
    custom_cover: str = ""  # имя файла своей обложки в covers/, пусто — встроенная
    added_at: str = ""
    last_opened_at: str = ""

    @property
    def display_title(self) -> str:
        """Название для UI: пользовательское, иначе выведенное из файла."""
        return self.custom_title or self.title

    @property
    def display_author(self) -> str:
        """Автор для UI: пользовательский, иначе выведенный из файла."""
        return self.custom_author or self.author

    @property
    def effective_cover(self) -> str:
        """Имя файла обложки для показа: своя поверх встроенной, пусто — нет."""
        return self.custom_cover or self.cover

    def to_dict(self) -> dict:
        return {
            "book_id": self.book_id,
            "path": self.path,
            "title": self.title,
            "author": self.author,
            "format": self.format,
            "chapters": self.chapters,
            "words": self.words,
            "size_bytes": self.size_bytes,
            "cover": self.cover,
            "collection": self.collection,
            "custom_title": self.custom_title,
            "custom_author": self.custom_author,
            "custom_cover": self.custom_cover,
            "added_at": self.added_at,
            "last_opened_at": self.last_opened_at,
        }

    @classmethod
    def from_dict(cls, data: object) -> BookRecord:
        """Строгий разбор записи стора; TypeError/ValueError — запись битая, стор пропустит."""
        if not isinstance(data, dict):
            raise TypeError("запись библиотеки не является объектом")

        def text_field(name: str, default: str = "") -> str:
            value = data.get(name, default)
            if not isinstance(value, str):
                raise TypeError(f"поле {name} не является строкой")
            return value

        def int_field(name: str) -> int:
            value = data.get(name, 0)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"поле {name} не является целым числом")
            return value

        book_id = text_field("book_id")
        path = text_field("path")
        if not book_id or not path:
            raise ValueError("у записи библиотеки нет book_id или пути")
        fmt = text_field("format", "txt")
        return cls(
            book_id=book_id,
            path=path,
            title=text_field("title"),
            author=text_field("author"),
            format=fmt
            if fmt in ("txt", "epub", "fb2", "md", "html", "docx", "odt", "rtf")
            else "txt",
            chapters=int_field("chapters"),
            words=int_field("words"),
            size_bytes=int_field("size_bytes"),
            cover=text_field("cover"),
            # Поле появилось после v1 стора: старые записи без него — без коллекции.
            collection=text_field("collection"),
            # Поля пользовательских метаданных (#56): у старых записей пусты.
            custom_title=text_field("custom_title"),
            custom_author=text_field("custom_author"),
            custom_cover=text_field("custom_cover"),
            added_at=text_field("added_at"),
            last_opened_at=text_field("last_opened_at"),
        )

    def touched(self, when: str) -> BookRecord:
        """Копия с обновлённым ``last_opened_at`` (и добавленным ``added_at``)."""
        return replace(
            self,
            added_at=self.added_at or when,
            last_opened_at=when,
        )


def title_from_filename(path: str | Path) -> str:
    """Человекочитаемый заголовок из имени файла: ``my-book_v2.txt`` → «my book v2»."""
    stem = Path(path).stem.strip()
    stem = re.sub(r"[_-]+", " ", stem)
    stem = " ".join(stem.split())
    return stem or "Без названия"


def guess_title(text: str, fallback: str) -> str:
    """Угадать заголовок .txt по первым строкам; иначе ``fallback``.

    Кандидат — первая непустая строка длиной 2–120 знаков без финальной
    пунктуации предложения (точка/запятая/восклицание в конце — это
    абзац прозы, а не титул). Строки-маркеры глав («Глава 1») пропускаются:
    у книги без титульной страницы имя файла информативнее.
    """
    for line in text.splitlines()[:8]:
        candidate = " ".join(line.split())
        candidate = re.sub(r"^#{1,6}\s+", "", candidate)  # markdown-заголовок как титул
        if not candidate:
            continue
        if _CHAPTER_MARKER_RE.match(candidate):
            continue
        if 2 <= len(candidate) <= 120 and candidate[-1] not in ".,!?;:…":
            return candidate
        break  # первая содержательная строка — проза, дальше титула нет
    return fallback


def build_record(
    *,
    book_id: str,
    path: str | Path,
    title: str = "",
    author: str = "",
    format: str = "txt",
    chapters: int = 0,
    words: int = 0,
    size_bytes: int = 0,
    cover: str = "",
    collection: str = "",
    custom_title: str = "",
    custom_author: str = "",
    custom_cover: str = "",
    text: str | None = None,
    now: str | None = None,
) -> BookRecord:
    """Собрать запись библиотеки; пустой title угадывается по имени файла/тексту."""
    resolved_title = title.strip()
    if not resolved_title:
        resolved_title = guess_title(text, "") if text else ""
    if not resolved_title:
        resolved_title = title_from_filename(path)
    moment = now or utc_now_iso()
    return BookRecord(
        book_id=book_id,
        path=str(path),
        title=resolved_title,
        author=author.strip(),
        format=format if format in ("epub", "fb2", "md", "html", "docx", "odt", "rtf") else "txt",
        chapters=max(0, chapters),
        words=max(0, words),
        size_bytes=max(0, size_bytes),
        cover=cover,
        collection=collection.strip(),
        custom_title=custom_title.strip(),
        custom_author=custom_author.strip(),
        custom_cover=custom_cover,
        added_at=moment,
        last_opened_at=moment,
    )


@dataclass(frozen=True)
class ImportSummary:
    """Итог импорта папки: добавлено / обновлено / пропущено / ошибки.

    ``skipped`` — файлы, уже бывшие в библиотеке неизменно (пропущены
    по кэшу хэша без повторного чтения); ``cancelled`` — импорт
    прерван пользователем до конца списка.
    """

    added: int = 0
    updated: int = 0
    skipped: int = 0
    errors: tuple[tuple[str, str], ...] = ()
    cancelled: bool = False

    @property
    def total(self) -> int:
        return self.added + self.updated + self.skipped


def iter_book_files(root: str | Path) -> list[Path]:
    """Все книги и документы под папкой рекурсивно, по возрастанию пути.

    Включает .txt/.epub/.fb2 и документы .md/.html/.docx/.odt/.rtf
    (импортируются в библиотеку как неструктурированные книги);
    картинки и служебные файлы не трогаем; отсутствующая папка даёт
    пустой список, а не исключение.
    """
    folder = Path(root)
    if not folder.is_dir():
        return []
    return sorted(
        (
            path
            for path in folder.rglob("*")
            if path.is_file()
            and (
                path.suffix.casefold() in BOOK_SUFFIXES or path.name.casefold().endswith(".fb2.zip")
            )
        ),
        key=lambda path: str(path).casefold(),
    )


def find_file_by_book_id(
    book_id: str,
    folders: Iterable[str | Path],
    *,
    max_files: int = 20_000,
) -> Path | None:
    """Найти файл книги по её ``book_id`` среди известных папок.

    Папки обходятся рекурсивно по книжным суффиксам (``iter_book_files``,
    дубли папок пропускаются), каждый кандидат хэшируется
    (``book_id_for_path`` с его кэшем); совпадение по содержимому —
    книга просто переехала. ``max_files`` — предохранитель от
    гигантских деревьев: сверх лимита возвращаем ``None``.
    """
    if not book_id:
        return None
    seen_dirs: set[str] = set()
    examined = 0
    for folder in folders:
        root = Path(folder)
        if str(root) in seen_dirs or not root.is_dir():
            continue
        seen_dirs.add(str(root))
        for candidate in iter_book_files(root):
            examined += 1
            if examined > max_files:
                return None
            if book_id_for_path(candidate) == book_id:
                return candidate
    return None


def sort_records(records: list[BookRecord], order: str = "recent") -> list[BookRecord]:
    """Порядок карточек библиотеки: недавние / по названию / по автору."""
    if order == "title":
        key = lambda r: (r.display_title.casefold(), r.display_author.casefold())
    elif order == "author":
        # Без автора — в конец: флаг 1 у пустого автора, 0 у указанного.
        key = lambda r: (
            (1, "") if not r.display_author else (0, r.display_author.casefold()),
            r.display_title.casefold(),
        )
    else:
        key = lambda r: (r.last_opened_at, r.added_at)
        return sorted(records, key=key, reverse=True)
    return sorted(records, key=key)
