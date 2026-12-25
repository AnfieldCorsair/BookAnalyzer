# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Аналитика «Лаборатории текста»: шесть вкладок без UI.

Функции выросли из соответствующих вкладок legacy 0.1.0; известные
дефекты оригинала (двойной подсчёт диалогов, подстрочная подсветка
повторов и т.п.) исправлены и оговорены в docstring'ах, приближённые
эвристики оставлены сознательно и тоже отмечены.
"""

from __future__ import annotations

import bisect
import re
from collections import Counter

from .models import (
    Chapter,
    DialogueBalance,
    MentionRow,
    MentionTable,
    ProofreadIssue,
    Repetition,
    SentenceInfo,
    WordCount,
)

# Версия алгоритмов вкладок аналитики. Входит в ключ кэша окон аналитики
# в главном окне: изменили расчёт — инкремент, чтобы старые окна из кэша
# не показывали устаревшие таблицы.
ANALYSIS_ALGORITHM_VERSION = 1

# Стоп-слова legacy (в исходнике «что» и «как» были продублированы —
# в множестве это не влияет на результат, здесь оставлены уникальные:
# 86 слов). Порядок не важен, используется только проверка принадлежности.
STOP_WORDS = frozenset({
    "и", "в", "во", "не", "на", "я", "быть", "он", "с", "что", "а", "по",
    "это", "она", "этот", "к", "но", "они", "мы", "как", "из", "у",
    "который", "то", "за", "свой", "весь", "год", "от", "так", "о", "для",
    "ты", "же", "все", "тот", "мочь", "вы", "человек", "такой", "его",
    "сказать", "только", "или", "еще", "бы", "себя", "один", "уже", "до",
    "время", "если", "сам", "когда", "другой", "вот", "говорить", "наш",
    "мой", "там", "стал", "при", "где", "нет", "под", "ну", "какой",
    "дело", "хоть", "ни", "теперь", "ли", "чем", "после", "над", "кто",
    "да", "даже", "тут", "потому", "чего", "лишь", "свое", "своя", "свои",
    "себе",
})

_WORD_RE = re.compile(r"\w+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<!\w\.\w.)(?<![A-Z][a-z]\.)(?<=\.|\?|\!)\s")
_QUOTED_RE = re.compile(r"«.+?»")
_LETTER_RE = re.compile(r"[а-яА-Яa-zA-Z]")
_DASH_PREFIXES = ("-", "—", "–")


# --- Вкладка «Общее» -------------------------------------------------------


def dialogue_balance(text: str) -> DialogueBalance:
    """Баланс авторского текста и диалогов, как в legacy.

    Диалогом считается строка, начинающаяся (после strip) с дефиса/тире
    (целиком, один раз), либо — для остальных строк — все фрагменты
    в кавычках «…». Legacy прибавлял кавычки и к тире-строкам, из-за чего
    «- Реплика «цитата»» считалась дважды и процент диалогов мог превысить
    100%; теперь строка учитывается один раз (``elif``), процент не выше 100
    для построчно неперекрывающихся фрагментов.
    """
    total_len = len(text)
    dialogue_chars = 0
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(_DASH_PREFIXES):
            dialogue_chars += len(s)
        else:
            dialogue_chars += sum(len(m) for m in _QUOTED_RE.findall(s))

    dialogue_pct = (dialogue_chars / total_len) * 100 if total_len > 0 else 0
    return DialogueBalance(
        dialogue_chars=dialogue_chars,
        total_chars=total_len,
        dialogue_percent=dialogue_pct,
        author_percent=100 - dialogue_pct,
    )


def water_percentage(text: str) -> float:
    """Процент стоп-слов («водность») среди всех слов ``\\w+`` в нижнем регистре."""
    words = _WORD_RE.findall(text.lower())
    if not words:
        return 0.0
    stop_count = sum(1 for w in words if w in STOP_WORDS)
    return (stop_count / len(words)) * 100


def water_level(percent: float) -> str:
    """Подпись уровня водности из legacy (пороги 30% и 40%)."""
    if percent > 40:
        return "Текст пересушен или слишком водянист (>40%). Проверь предлоги и местоимения."
    if percent > 30:
        return "Многовато воды (30-40%)"
    return "Норма (до 30%)"


# --- Вкладка «Слова» -------------------------------------------------------


def top_words(text: str, limit: int = 50) -> list[WordCount]:
    """Топ частых слов: длина > 1, не числа и не стоп-слова.

    Порядок при равных счётчиках — порядок первого появления
    (``Counter.most_common``), как в legacy.
    """
    words = _WORD_RE.findall(text.lower())
    filtered = [
        w for w in words if w not in STOP_WORDS and len(w) > 1 and not w.isdigit()
    ]
    return [WordCount(word, count) for word, count in Counter(filtered).most_common(limit)]


# --- Вкладка «Предложения» ---------------------------------------------------


def longest_sentences(chapters: list[Chapter], limit: int = 50) -> list[SentenceInfo]:
    """Топ самых длинных предложений (по числу слов) по всем главам.

    Разбиение — legacy-шаблон с защитой от «т.д.» и инициалов; фильтр:
    длина > 15 символов, есть кириллические/латинские буквы, не заканчивается
    на «:». Сортировка стабильна при равных длинах (порядок глав и текста).
    """
    sentences: list[SentenceInfo] = []
    for chapter in chapters:
        for raw in _SENTENCE_SPLIT_RE.split(chapter.content):
            s = raw.strip()
            if len(s) > 15 and _LETTER_RE.search(s) and not s.endswith(":"):
                sentences.append(
                    SentenceInfo(
                        word_count=len(s.split()),
                        chapter_title=chapter.title,
                        text=s,
                    )
                )
    sentences.sort(key=lambda item: item.word_count, reverse=True)
    return sentences[:limit]


# --- Вкладка «Повторы» -------------------------------------------------------


def find_repetitions(
    chapters: list[Chapter], *, window_size: int = 40
) -> list[Repetition]:
    """Близкие повторы слов внутри каждой главы (тавтологии).

    Для каждого слова ищется его следующее вхождение в пределах
    ``window_size`` слов вперёд (смещения 1..window_size-1); стоп-слова
    и слова короче 4 символов пропускаются, сравнение — без учёта
    регистра. Контекст — 3 слова до первого и 3 слова после второго
    вхождения; повтор помечается как ``[СЛОВО]``.

    Выделение ``[СЛОВО]`` — по токенам контекста (подчёркиваются оба
    вхождения пары в их исходном написании); legacy делал ``str.replace``,
    который задевал подстроки внутри других слов («мама» внутри «мамаша»)
    и пропускал второе вхождение при другом регистре.

    Реализация: позиции каждого слова индексируются один раз, следующее
    вхождение ищется бинарным поиском — O(n log n) вместо вложенного
    окна O(n·window). Порядок и состав результатов совпадают с наивным
    перебором (покрыто дифференциальным тестом).
    """
    repetitions: list[Repetition] = []
    for chapter in chapters:
        words = _WORD_RE.findall(chapter.content)
        lowered = [w.lower() for w in words]

        positions: dict[str, list[int]] = {}
        for index, w_lower in enumerate(lowered):
            positions.setdefault(w_lower, []).append(index)

        for i, w_lower in enumerate(lowered):
            if w_lower in STOP_WORDS or len(w_lower) < 4:
                continue
            occurrences = positions[w_lower]
            next_pos_index = bisect.bisect_right(occurrences, i)
            if next_pos_index >= len(occurrences):
                continue
            j = occurrences[next_pos_index] - i
            if j >= window_size:
                continue

            pair_index = i + j
            start = max(0, i - 3)
            end = min(len(words), pair_index + 4)
            first_form, second_form = words[i], words[pair_index]
            marked = [
                f"[{token.upper()}]"
                if token in (first_form, second_form)
                else token
                for token in words[start:end]
            ]
            repetitions.append(
                Repetition(
                    chapter_title=chapter.title,
                    word=words[i],
                    context=" ".join(marked),
                )
            )
    return repetitions


# --- Вкладка «Герои» ---------------------------------------------------------


def parse_names(value: str) -> list[str]:
    """Разбор поля «Имена (через запятую)» как в legacy UI."""
    return [name.strip() for name in value.split(",") if name.strip()]


def count_mentions(chapters: list[Chapter], names: list[str]) -> MentionTable:
    """Подстрочный подсчёт упоминаний каждого имени по каждой главе.

    Известная особенность legacy: ``str.count`` без границ слова —
    «Сигнал» найдётся и внутри «Сигнала».
    """
    rows: list[MentionRow] = []
    for chapter in chapters:
        content_lower = chapter.content.lower()
        counts = tuple(content_lower.count(name.lower()) for name in names)
        rows.append(MentionRow(chapter_title=chapter.title, counts=counts))
    return MentionTable(names=tuple(names), rows=tuple(rows))


# --- Вкладка «Корректор» -----------------------------------------------------

DOUBLE_SPACE_LABEL = "Двойной пробел"
SPACE_BEFORE_PUNCT_LABEL = "Пробел перед знаком"
MISSING_SPACE_LABEL = "Слитно знаки"

_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([.,:;!?])")
_MISSING_SPACE_RE = re.compile(r"([.,:;!?])([а-яА-Яa-zA-Z])")


def proofread(text: str) -> list[ProofreadIssue]:
    """Построчная проверка трёх правил оформления, как в legacy.

    По каждому непустому полю строки — не более одного замечания на правило:
    двойные пробелы, пробел перед знаком препинания, отсутствие пробела
    после знака перед буквой. Контекст — вся строка с помеченным местом
    (правила 2–3 метят только первое вхождение — как нашла регулярка;
    legacy заменял все одинаковые подстроки). Пустые строки пропускаются.
    """
    issues: list[ProofreadIssue] = []
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue

        if "  " in line:
            issues.append(
                ProofreadIssue(
                    DOUBLE_SPACE_LABEL,
                    line.replace("  ", "[__]"),
                    line_number,
                )
            )

        found = _SPACE_BEFORE_PUNCT_RE.search(line)
        if found:
            issues.append(
                ProofreadIssue(
                    SPACE_BEFORE_PUNCT_LABEL,
                    line.replace(found.group(0), f"[_]{found.group(1)}", 1),
                    line_number,
                )
            )

        found = _MISSING_SPACE_RE.search(line)
        # Проверка на числа в legacy недостижима (вторая группа —
        # только буквы); сохранена для паритета с оригиналом.
        if found and not (found.group(1) == "." and found.group(2).isdigit()):
            issues.append(
                ProofreadIssue(
                    MISSING_SPACE_LABEL,
                    line.replace(found.group(0), f"{found.group(1)}|{found.group(2)}", 1),
                    line_number,
                )
            )
    return issues
