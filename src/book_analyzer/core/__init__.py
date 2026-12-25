# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Чистое ядро BookAnalyzer: анализ текста без UI-зависимостей.

PySide6 UI использует этот пакет как единственный источник логики.
"""

from .analysis import (
    DOUBLE_SPACE_LABEL,
    MISSING_SPACE_LABEL,
    SPACE_BEFORE_PUNCT_LABEL,
    STOP_WORDS,
    count_mentions,
    dialogue_balance,
    find_repetitions,
    longest_sentences,
    parse_names,
    proofread,
    top_words,
    water_level,
    water_percentage,
)
from .annotations import (
    HIGHLIGHT_COLOR_LABELS,
    HIGHLIGHT_COLORS,
    MAX_QUOTE_LENGTH,
    Annotation,
    create_anchor,
    export_markdown,
    find_duplicate,
    resolve_anchor,
    sort_annotations,
)
from .chapters import (
    chapters_containing,
    clamp_chapter_index,
    find_occurrences,
    split_chapters,
)
from .epub import EpubBook, EpubError, epub_to_text, is_epub_bytes, parse_epub
from .models import (
    BookStats,
    Chapter,
    DialogueBalance,
    MentionRow,
    MentionTable,
    ProofreadIssue,
    Repetition,
    SentenceInfo,
    WordCount,
    sentence_preview,
)
from .stats import basic_stats, format_int, format_reading_time
from .text_io import (
    book_id_for_bytes,
    book_id_for_path,
    decode_book_bytes,
    read_book,
    read_book_bytes,
    read_book_full,
)

__all__ = [
    "DOUBLE_SPACE_LABEL",
    "HIGHLIGHT_COLORS",
    "HIGHLIGHT_COLOR_LABELS",
    "MAX_QUOTE_LENGTH",
    "MISSING_SPACE_LABEL",
    "SPACE_BEFORE_PUNCT_LABEL",
    "STOP_WORDS",
    "Annotation",
    "BookStats",
    "Chapter",
    "DialogueBalance",
    "EpubBook",
    "EpubError",
    "MentionRow",
    "MentionTable",
    "ProofreadIssue",
    "Repetition",
    "SentenceInfo",
    "WordCount",
    "basic_stats",
    "book_id_for_bytes",
    "book_id_for_path",
    "chapters_containing",
    "clamp_chapter_index",
    "count_mentions",
    "create_anchor",
    "decode_book_bytes",
    "dialogue_balance",
    "epub_to_text",
    "export_markdown",
    "find_duplicate",
    "find_occurrences",
    "find_repetitions",
    "format_int",
    "format_reading_time",
    "is_epub_bytes",
    "longest_sentences",
    "parse_epub",
    "parse_names",
    "proofread",
    "read_book",
    "read_book_bytes",
    "read_book_full",
    "resolve_anchor",
    "sentence_preview",
    "sort_annotations",
    "split_chapters",
    "top_words",
    "water_level",
    "water_percentage",
]
