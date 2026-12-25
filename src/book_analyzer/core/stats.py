# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Базовая статистика книги: символы, слова, страницы, время чтения."""

from __future__ import annotations

import math

from .models import BookStats

CHARS_PER_PAGE_A4 = 1800
CHARS_PER_PAGE_A5 = 1000
WORDS_PER_MINUTE = 200


def basic_stats(text: str) -> BookStats:
    """Статистика как в главном окне legacy.

    Слова считаются ``text.split()`` (по пробельным символам, с пунктуацией),
    страницы и время чтения — через ``math.ceil``, пустой текст даёт нули.
    """
    words = len(text.split())
    return BookStats(
        chars=len(text),
        words=words,
        pages_a4=math.ceil(len(text) / CHARS_PER_PAGE_A4),
        pages_a5=math.ceil(len(text) / CHARS_PER_PAGE_A5),
        reading_minutes=math.ceil(words / WORDS_PER_MINUTE),
    )


def format_reading_time(minutes: int) -> str:
    """Формат legacy: «N мин» до часа, иначе «H ч M мин»."""
    if minutes < 60:
        return f"{minutes} мин"
    return f"{minutes // 60} ч {minutes % 60} мин"


def format_int(number: int) -> str:
    """Число с пробелами между тысячами, как в legacy-лейблах статистики."""
    return f"{number:,}".replace(",", " ")
