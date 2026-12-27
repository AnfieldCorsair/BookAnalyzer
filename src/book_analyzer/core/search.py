# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Поиск по тексту книги и по папке с любыми текстовыми файлами.

Ядро волны C без UI: совпадения с контекстом-сниппетом, номером строки
и привязкой к главе (у EPUB/FB2 — по структуре, у прочих форматов —
по разбиению на «Глава N»); поиск по папке проходит все поддерживаемые
``extract`` форматы, битые и слишком большие файлы собирает в ошибки,
а не падает. UI (панель в читалке, окно папкового поиска) строится на
этих функциях в следующих под-волнах C2/C3.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .chapters import split_chapters
from .extract import (
    ExtractedDocument,
    ExtractError,
    classify_text_name,
    extract_document_from_path,
    iter_searchable_files,
)
from .models import Chapter
from .text_io import detect_encoding

__all__ = [
    "DEFAULT_MAX_HITS",
    "MAX_FOLDER_FILE_SIZE",
    "BookSearchHit",
    "BookSearchPage",
    "FolderFileResult",
    "FolderSearchResult",
    "FolderSearchStarted",
    "SearchHit",
    "TextMatch",
    "chapter_spans",
    "count_in_book",
    "search_folder",
    "search_folder_stream",
    "search_in_book",
    "search_in_document",
    "search_in_text",
]

# Файлы крупнее лимита: текстовые форматы ищутся потоково по кускам (#23),
# прочие (zip-контейнеры) — как раньше, записью в ошибки.
MAX_FOLDER_FILE_SIZE = 64 * 1024 * 1024
DEFAULT_MAX_HITS = 2000  # потолок материализованных совпадений папкового поиска


@dataclass(frozen=True)
class TextMatch:
    """Одно вхождение в плоском тексте."""

    offset: int  # смещение в символах от начала текста
    matched: str  # сам совпавший фрагмент (с учётом регистра текста)
    snippet: str  # контекст вокруг, переносы схлопнуты в пробелы


@dataclass(frozen=True)
class BookSearchHit:
    """Совпадение внутри книги: позиция + глава, чтобы прыгнуть к месту."""

    offset: int
    line_no: int  # 1-based
    chapter_index: int | None
    chapter_title: str
    snippet: str
    matched: str


@dataclass(frozen=True)
class BookSearchPage:
    """Одна страница глубокого поиска: совпадения, точный итог, спаны глав.

    Один проход по тексту даёт всё три: окно совпадений [offset,
    offset+limit), их общее число по книге и разрешённые спаны глав
    (переданные готовые — как есть; иначе посчитанные один раз здесь).
    Читалке раньше требовалось три полных прохода на первую страницу
    (``count_in_book`` + ``search_in_book`` + ``chapter_spans``) и заново
    спаны на каждую следующую страницу (P0-6).
    """

    hits: tuple[BookSearchHit, ...]
    total: int
    spans: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class SearchHit:
    """Совпадение в одном файле папки."""

    file_path: str
    format: str
    offset: int
    line_no: int  # 1-based, в извлечённом тексте файла
    chapter_index: int | None
    chapter_title: str
    snippet: str
    matched: str


@dataclass(frozen=True)
class FolderSearchResult:
    """Итог поиска по папке: хиты (потолок ``max_hits``), точные счётчики, ошибки."""

    hits: tuple[SearchHit, ...]
    total_matches: int  # настоящее число совпадений (может превышать len(hits))
    files_searched: int  # успешно извлечённых файлов
    file_counts: dict[str, int] = field(default_factory=dict)  # путь -> совпадений
    errors: tuple[tuple[str, str], ...] = ()  # (путь, причина пропуска)
    truncated: bool = False  # хиты обрезаны потолком max_hits
    cancelled: bool = False  # проход остановлен отменой (cancel_check)

    @property
    def files_with_matches(self) -> int:
        return len(self.file_counts)


@dataclass(frozen=True)
class FolderSearchStarted:
    """Первое событие потока: сколько файлов предстоит обойти.

    UI раньше сам обходил папку ради знаменателя прогресса, а воркер
    обходил её второй раз внутри потока (perf #13). Теперь список файлов
    собирает ядро один раз и первым событием сообщает его размер.
    """

    total_files: int


@dataclass(frozen=True)
class FolderFileResult:
    """Промежуточный итог по одному файлу потокового поиска (см. ``search_folder_stream``)."""

    file_path: str
    hits: tuple[SearchHit, ...] = ()
    count: int = 0  # точное число совпадений в файле (при отмене — частичное)
    error: str = ""  # причина пропуска; пусто — файл успешно прочитан
    searched: bool = True  # файл успешно извлечён/прочитан потоково


def _compile_pattern(query: str, *, case_sensitive: bool, whole_word: bool) -> re.Pattern:
    if not query or not query.strip():
        raise ValueError("пустой поисковый запрос")
    pattern = re.escape(query)
    if whole_word:
        pattern = r"(?<!\w)" + pattern + r"(?!\w)"
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(pattern, flags)


def _make_snippet(text: str, start: int, end: int, context: int) -> str:
    lo = max(0, start - context)
    hi = min(len(text), end + context)
    chunk = re.sub(r"\s+", " ", text[lo:hi]).strip()
    prefix = "…" if lo > 0 else ""
    suffix = "…" if hi < len(text) else ""
    return f"{prefix}{chunk}{suffix}"


def _find_in_text(
    text: str, pattern: re.Pattern, context: int, cap: int, skip: int = 0
) -> tuple[list[TextMatch], int]:
    """Совпадения окна [skip, skip+cap) плюс точное общее число совпадений."""
    matches: list[TextMatch] = []
    total = 0
    for match in pattern.finditer(text):
        index = total
        total += 1
        if skip <= index < skip + cap:
            matches.append(
                TextMatch(
                    offset=match.start(),
                    matched=match.group(),
                    snippet=_make_snippet(text, match.start(), match.end(), context),
                )
            )
    return matches, total


def count_in_book(
    text: str,
    query: str,
    *,
    case_sensitive: bool = False,
    whole_word: bool = False,
) -> int:
    """Точное число совпадений запроса в книге без материализации сниппетов."""
    pattern = _compile_pattern(
        query, case_sensitive=case_sensitive, whole_word=whole_word
    )
    return sum(1 for _ in pattern.finditer(text))


def _line_starts(text: str) -> list[int]:
    return [0] + [m.end() for m in re.finditer("\n", text)]


def chapter_spans(text: str, chapters: Sequence[Chapter]) -> list[tuple[int, int]]:
    """Диапазоны тел глав в полном тексте последовательным поиском с курсора.

    Текст книги склеен из ``title\\n\\ncontent`` (EPUB/FB2) или разрезан
    ``split_chapters`` (..txt) — тело главы находится в тексте как
    подстрока; пустая глава получает пустой диапазон в текущей позиции.
    """
    spans: list[tuple[int, int]] = []
    cursor = 0
    for chapter in chapters:
        content = chapter.content
        start = text.find(content, cursor) if content else -1
        if start == -1 and content:  # напр., CRLF против \n в склейке split_chapters
            first_line = next(
                (line for line in content.splitlines() if line.strip()), ""
            )
            if first_line:
                at = text.find(first_line, cursor)
                if at != -1:
                    start = at - content.find(first_line)
        if start == -1 and chapter.title:
            at = text.find(chapter.title, cursor)
            if at != -1:
                start = at
        if start == -1:
            spans.append((cursor, cursor))
            continue
        end = start + (len(content) if content else len(chapter.title))
        spans.append((start, end))
        cursor = end
    return spans


def _chapter_at(starts: Sequence[int], offset: int) -> int | None:
    """Индекс главы по смещению; ``starts`` предвычисляются один раз на поиск.

    Раньше список стартов строился на каждый вызов (каждое совпадение) —
    O(совпадений × глав): на большой книге без лимита это квадратично.
    """
    index = bisect_right(starts, offset) - 1
    return index if index >= 0 else None


def search_in_text(
    text: str,
    query: str,
    *,
    case_sensitive: bool = False,
    whole_word: bool = False,
    context: int = 80,
    limit: int | None = None,
) -> list[TextMatch]:
    """Все вхождения ``query`` в плоском тексте (по умолчанию без учёта регистра)."""
    pattern = _compile_pattern(
        query, case_sensitive=case_sensitive, whole_word=whole_word
    )
    cap = limit if limit is not None else 1 << 62
    matches, _ = _find_in_text(text, pattern, context, cap)
    return matches


def search_book_page(
    text: str,
    chapters: Sequence[Chapter] | None,
    query: str,
    *,
    case_sensitive: bool = False,
    whole_word: bool = False,
    context: int = 80,
    limit: int | None = None,
    spans: Sequence[tuple[int, int]] | None = None,
    offset: int = 0,
) -> BookSearchPage:
    """Страница совпадений одним проходом: окно + точный итог + спаны глав.

    ``spans`` — готовые спаны из извлечения (#21): если переданы и совпадают
    числом с главами, подстрочный поиск spans не выполняется; разрешённые
    спаны возвращаются в результате, чтобы вызывающий закэшировал их и не
    пересчитывал на следующих страницах. Номер строки считается инкрементным
    проходом по переносу между соседними совпадениями (эквивалентно bisect
    по списку стартов строк, но без материализации списка на весь текст).
    """
    pattern = _compile_pattern(
        query, case_sensitive=case_sensitive, whole_word=whole_word
    )
    cap = limit if limit is not None else 1 << 62
    matches, total = _find_in_text(text, pattern, context, cap, skip=offset)
    if spans is not None and chapters and len(spans) == len(chapters):
        resolved_spans: list[tuple[int, int]] | None = list(spans)
    else:
        resolved_spans = chapter_spans(text, chapters) if chapters else None
    span_starts = [start for start, _ in resolved_spans] if resolved_spans else None
    hits: list[BookSearchHit] = []
    line_no = 1
    scanned_to = 0
    for match in matches:
        line_no += text.count("\n", scanned_to, match.offset)
        scanned_to = match.offset
        index = _chapter_at(span_starts, match.offset) if span_starts is not None else None
        hits.append(
            BookSearchHit(
                offset=match.offset,
                line_no=line_no,
                chapter_index=index,
                chapter_title=chapters[index].title if index is not None and chapters else "",
                snippet=match.snippet,
                matched=match.matched,
            )
        )
    return BookSearchPage(
        hits=tuple(hits),
        total=total,
        spans=tuple(resolved_spans) if resolved_spans is not None else (),
    )


def search_in_book(
    text: str,
    chapters: Sequence[Chapter] | None,
    query: str,
    *,
    case_sensitive: bool = False,
    whole_word: bool = False,
    context: int = 80,
    limit: int | None = None,
    spans: Sequence[tuple[int, int]] | None = None,
    offset: int = 0,
) -> list[BookSearchHit]:
    """Совпадения в тексте книги с привязкой к главе (для прыжка в читалке).

    Тонкая обёртка над ``search_book_page``: страница — тем же одним
    проходом, просто вызывающему не нужны итог и спаны.
    """
    return list(
        search_book_page(
            text,
            chapters,
            query,
            case_sensitive=case_sensitive,
            whole_word=whole_word,
            context=context,
            limit=limit,
            spans=spans,
            offset=offset,
        ).hits
    )

def _document_hits(
    doc: ExtractedDocument,
    file_path: str,
    pattern: re.Pattern,
    context: int,
    cap: int,
    chapter_keyword: str,
) -> tuple[list[SearchHit], int]:
    chapters: Sequence[Chapter] | None = doc.chapters
    if not chapters and chapter_keyword:
        # У форматов без структуры попробуем «Глава N»: одна вводная глава
        # означает «заголовков не нашлось» — тогда главу не приписываем.
        split = split_chapters(doc.text, chapter_keyword)
        chapters = split if len(split) > 1 else None
    if doc.chapter_spans and chapters and len(doc.chapter_spans) == len(chapters):
        spans = list(doc.chapter_spans)  # построены при извлечении (#21)
    else:
        spans = chapter_spans(doc.text, chapters) if chapters else None
    starts = _line_starts(doc.text)
    span_starts = [start for start, _ in spans] if spans else None
    matches, total = _find_in_text(doc.text, pattern, context, cap)
    hits: list[SearchHit] = []
    for match in matches:
        index = _chapter_at(span_starts, match.offset) if span_starts is not None else None
        hits.append(
            SearchHit(
                file_path=file_path,
                format=doc.format,
                offset=match.offset,
                line_no=bisect_right(starts, match.offset),
                chapter_index=index,
                chapter_title=chapters[index].title if index is not None and chapters else "",
                snippet=match.snippet,
                matched=match.matched,
            )
        )
    return hits, total


def search_in_document(
    doc: ExtractedDocument,
    query: str,
    *,
    file_path: str = "",
    case_sensitive: bool = False,
    whole_word: bool = False,
    context: int = 80,
    chapter_keyword: str = "глава",
    limit: int | None = None,
) -> list[SearchHit]:
    """Совпадения в извлечённом документе (одном файле)."""
    pattern = _compile_pattern(
        query, case_sensitive=case_sensitive, whole_word=whole_word
    )
    cap = limit if limit is not None else 1 << 62
    hits, _ = _document_hits(doc, file_path, pattern, context, cap, chapter_keyword)
    return hits


def _error_text(exc: BaseException) -> str:
    return str(exc) or type(exc).__name__


# ---------------------------------------------------------------------------
# Потоковый поиск: по одному файлу за событие, большие тексты — по кускам (#23)
# ---------------------------------------------------------------------------

# RTF здесь нет: потоковый поиск идёт по сырому тексту, а кириллица в RTF
# обычно экранирована как \uN — совпадения терялись бы.
_STREAMABLE_FORMATS = frozenset({"txt", "md", "html"})
_STREAM_CHUNK_BYTES = 256 * 1024


def _stream_file_hits(
    path: Path,
    file_path: str,
    fmt: str,
    pattern: re.Pattern,
    query_len: int,
    context: int,
    cap: int,
    cancel_check=None,
) -> tuple[list[SearchHit], int]:
    """Совпадения большого текстового файла без загрузки целиком в память.

    Файл читается кусками и декодируется инкрементально (кодировка — по
    пробному куску). Окна перекрываются хвостом длиннее любого совпадения,
    поэтому совпадения и границы целого слова на стыках кусков не теряются
    и не двоятся; счётчик точен до конца файла (при отмене — частичный).
    Привязки к главам у потокового файла нет (``chapter_title`` пуст).
    """
    import codecs

    overlap = context * 2 + query_len + 16
    holdback = query_len + context
    hits: list[SearchHit] = []
    total = 0
    tail = ""
    base = 0  # глобальный сдвиг начала tail
    emitted_until = 0  # совпадения со стартом левее уже посчитаны
    line_base = 0  # число "\n" до tail
    decoder = None
    with path.open("rb") as stream:
        while True:
            raw = stream.read(_STREAM_CHUNK_BYTES)
            done = not raw
            if decoder is None:
                # Проба без последних байтов: полный чанк может обрываться
                # посреди многобайтового символа, и детектор тогда ошибается.
                # (Короткий финальный чанк не обрывается — проба целиком.)
                sample = (
                    raw[:-32] if len(raw) >= _STREAM_CHUNK_BYTES else raw
                )
                encoding = detect_encoding(sample) if raw else "utf-8"
                decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
            chunk = decoder.decode(raw, final=done)
            if "\x00" in chunk and not tail:
                raise ExtractError("похоже на бинарный файл, а не на текст")
            window = tail + chunk
            if not window:
                break
            limit_end = len(window) if done else max(0, len(window) - holdback)
            for match in pattern.finditer(window):
                start = base + match.start()
                if start < emitted_until or match.start() >= limit_end:
                    continue
                total += 1
                if len(hits) < cap:
                    hits.append(
                        SearchHit(
                            file_path=file_path,
                            format=fmt,
                            offset=start,
                            line_no=line_base
                            + window.count("\n", 0, match.start())
                            + 1,
                            chapter_index=None,
                            chapter_title="",
                            snippet=_make_snippet(
                                window, match.start(), match.end(), context
                            ),
                            matched=match.group(),
                        )
                    )
            if done:
                break
            if cancel_check is not None and cancel_check():
                break
            cut = len(window) - overlap
            if cut <= 0:
                tail = window  # окно ещё короче перекрытия — копим дальше
                continue
            emitted_until = base + limit_end
            line_base += window[:cut].count("\n")
            base += cut
            tail = window[cut:]
    return hits, total


def search_folder_stream(
    folder: str | Path,
    query: str,
    *,
    recursive: bool = True,
    case_sensitive: bool = False,
    whole_word: bool = False,
    context: int = 80,
    max_hits: int = DEFAULT_MAX_HITS,
    max_file_size: int = MAX_FOLDER_FILE_SIZE,
    chapter_keyword: str = "глава",
    cancel_check=None,
):
    """Потоковый поиск по папке: событие на файл + итоговый результат в конце.

    Генерирует ``FolderSearchStarted`` (размер списка файлов), затем
    ``FolderFileResult`` по каждому файлу (частичные результаты UI показывает
    по мере готовности) и завершается ``FolderSearchResult``.
    Файлы крупнее ``max_file_size``: текстовые форматы (txt/md/html)
    ищутся потоково по кускам, остальные — записью в ``errors``.
    ``cancel_check`` (если задан) опрашивается между файлами и кусками:
    ``True`` останавливает проход, итог помечается ``cancelled``.
    """
    pattern = _compile_pattern(
        query, case_sensitive=case_sensitive, whole_word=whole_word
    )
    hits: list[SearchHit] = []
    file_counts: dict[str, int] = {}
    errors: list[tuple[str, str]] = []
    files_searched = 0
    total_matches = 0
    cancelled = False
    files = iter_searchable_files(folder, recursive=recursive)
    yield FolderSearchStarted(total_files=len(files))
    for path in files:
        if cancel_check is not None and cancel_check():
            cancelled = True
            break
        path_str = str(path)
        try:
            size = path.stat().st_size
        except OSError as exc:
            errors.append((path_str, _error_text(exc)))
            yield FolderFileResult(path_str, error=errors[-1][1], searched=False)
            continue
        fmt = classify_text_name(path.name) or "txt"
        room = max(0, max_hits - len(hits))
        try:
            if size > max_file_size and fmt not in _STREAMABLE_FORMATS:
                raise ExtractError("файл слишком большой для поиска")
            if size > max_file_size:
                file_hits, found = _stream_file_hits(
                    path,
                    path_str,
                    fmt,
                    pattern,
                    len(query),
                    context,
                    room,
                    cancel_check,
                )
            else:
                doc = extract_document_from_path(path)
                file_hits, found = _document_hits(
                    doc, path_str, pattern, context, room, chapter_keyword
                )
        except (ExtractError, OSError, RuntimeError, ValueError) as exc:
            errors.append((path_str, _error_text(exc)))
            yield FolderFileResult(path_str, error=errors[-1][1], searched=False)
            continue
        files_searched += 1
        if found:
            file_counts[path_str] = found
        hits.extend(file_hits)
        total_matches += found
        yield FolderFileResult(
            path_str, hits=tuple(file_hits), count=found, searched=True
        )
        if cancel_check is not None and cancel_check():
            cancelled = True
            break
    yield FolderSearchResult(
        hits=tuple(hits),
        total_matches=total_matches,
        files_searched=files_searched,
        file_counts=file_counts,
        errors=tuple(errors),
        truncated=total_matches > len(hits),
        cancelled=cancelled,
    )


def search_folder(
    folder: str | Path,
    query: str,
    *,
    recursive: bool = True,
    case_sensitive: bool = False,
    whole_word: bool = False,
    context: int = 80,
    max_hits: int = DEFAULT_MAX_HITS,
    max_file_size: int = MAX_FOLDER_FILE_SIZE,
    chapter_keyword: str = "глава",
    cancel_check=None,
) -> FolderSearchResult:
    """Поиск по всем текстовым файлам папки (синхронная обёртка потока).

    Бинарные и битые файлы не роняют поиск: они попадают в ``errors`` с
    причиной. ``total_matches`` и ``file_counts`` точны даже при обрезанных
    ``hits``. Реализация — ``search_folder_stream`` (#23).
    """
    result: FolderSearchResult | None = None
    for event in search_folder_stream(
        folder,
        query,
        recursive=recursive,
        case_sensitive=case_sensitive,
        whole_word=whole_word,
        context=context,
        max_hits=max_hits,
        max_file_size=max_file_size,
        chapter_keyword=chapter_keyword,
        cancel_check=cancel_check,
    ):
        if isinstance(event, FolderSearchResult):
            result = event
    if result is None:  # генератор всегда завершается итогом
        raise RuntimeError("search_folder_stream не дал итогового результата")
    return result
