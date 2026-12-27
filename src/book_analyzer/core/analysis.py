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
import heapq
import re
from collections import Counter
from collections.abc import Callable
from functools import lru_cache
from typing import Literal

from .models import (
    Chapter,
    DialogueBalance,
    MentionRow,
    MentionTable,
    ProofreadIssue,
    ProofreadScan,
    Repetition,
    RepetitionScan,
    SentenceInfo,
    WordCount,
)

# Версия алгоритмов вкладок аналитики. Входит в ключ кэша окон аналитики
# в главном окне: изменили расчёт — инкремент, чтобы старые окна из кэша
# не показывали устаревшие таблицы.
ANALYSIS_ALGORITHM_VERSION = 2  # v2: «Герои» — режимы точного слова и морфологии

# Стоп-слова legacy (в исходнике «что» и «как» были продублированы —
# в множестве это не влияет на результат, здесь оставлены уникальные:
# 86 слов). Порядок не важен, используется только проверка принадлежности.
STOP_WORDS = frozenset(
    {
        "и",
        "в",
        "во",
        "не",
        "на",
        "я",
        "быть",
        "он",
        "с",
        "что",
        "а",
        "по",
        "это",
        "она",
        "этот",
        "к",
        "но",
        "они",
        "мы",
        "как",
        "из",
        "у",
        "который",
        "то",
        "за",
        "свой",
        "весь",
        "год",
        "от",
        "так",
        "о",
        "для",
        "ты",
        "же",
        "все",
        "тот",
        "мочь",
        "вы",
        "человек",
        "такой",
        "его",
        "сказать",
        "только",
        "или",
        "еще",
        "бы",
        "себя",
        "один",
        "уже",
        "до",
        "время",
        "если",
        "сам",
        "когда",
        "другой",
        "вот",
        "говорить",
        "наш",
        "мой",
        "там",
        "стал",
        "при",
        "где",
        "нет",
        "под",
        "ну",
        "какой",
        "дело",
        "хоть",
        "ни",
        "теперь",
        "ли",
        "чем",
        "после",
        "над",
        "кто",
        "да",
        "даже",
        "тут",
        "потому",
        "чего",
        "лишь",
        "свое",
        "своя",
        "свои",
        "себе",
    }
)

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


def _word_counter(text: str) -> Counter[str]:
    """Частоты слов ``\\w+`` в нижнем регистре одним проходом по тексту."""
    return Counter(_WORD_RE.findall(text.lower()))


def water_percentage(text: str) -> float:
    """Процент стоп-слов («водность») среди всех слов ``\\w+`` в нижнем регистре."""
    percent, _ = water_and_top_words(text, limit=0)
    return percent


def water_and_top_words(text: str, limit: int = 50) -> tuple[float, list[WordCount]]:
    """Водность и топ слов за ОДИН проход токенизации (perf-аудит §5.1).

    Раньше вкладки «Общее» и «Слова» независимо токенизировали весь текст
    (на книге в 32 млн знаков — сотни миллисекунд каждая). Здесь один
    ``Counter`` обслуживает оба результата. Порядок ``top_words`` при равных
    счётчиках — порядок первого появления, как в legacy (``Counter``
    сохраняет порядок вставки; фильтрация не меняет относительный порядок).
    """
    counter = _word_counter(text)
    total_words = sum(counter.values())
    if not total_words:
        return 0.0, []
    stop_count = sum(count for word, count in counter.items() if word in STOP_WORDS)
    percent = (stop_count / total_words) * 100
    top = [
        WordCount(word, count)
        for word, count in counter.most_common()
        if word not in STOP_WORDS and len(word) > 1 and not word.isdigit()
    ][:limit]
    return percent, top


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
    _, top = water_and_top_words(text, limit=limit)
    return top


# --- Вкладка «Предложения» ---------------------------------------------------


def longest_sentences(chapters: list[Chapter], limit: int = 50) -> list[SentenceInfo]:
    """Топ самых длинных предложений (по числу слов) по всем главам.

    Разбиение — legacy-шаблон с защитой от «т.д.» и инициалов; фильтр:
    длина > 15 символов, есть кириллические/латинские буквы, не заканчивается
    на «:». Сортировка стабильна при равных длинах (порядок глав и текста).
    """
    # Потоковая куча размера ``limit``: SentenceInfo создаётся только для
    # попадающих в топ, книга из миллионов предложений не материализуется
    # целиком и не сортируется. Ключ (word_count, -seq): seq — порядковый
    # номер по книге; при равной длине раньше встреченное предложение
    # вытесняет позже встреченное - точь-в-точь как стабильная
    # сортировка прежней реализации.
    if limit <= 0:
        return []
    heap: list[tuple[int, int, SentenceInfo]] = []
    seq = 0
    for chapter in chapters:
        for raw in _SENTENCE_SPLIT_RE.split(chapter.content):
            s = raw.strip()
            if len(s) > 15 and _LETTER_RE.search(s) and not s.endswith(":"):
                word_count = len(s.split())
                key = (word_count, -seq)
                seq += 1
                if len(heap) < limit:
                    heapq.heappush(
                        heap,
                        (
                            *key,
                            SentenceInfo(
                                word_count=word_count,
                                chapter_title=chapter.title,
                                text=s,
                            ),
                        ),
                    )
                elif key > heap[0][:2]:
                    heapq.heapreplace(
                        heap,
                        (
                            *key,
                            SentenceInfo(
                                word_count=word_count,
                                chapter_title=chapter.title,
                                text=s,
                            ),
                        ),
                    )
    heap.sort(key=lambda entry: (-entry[0], -entry[1]))
    return [entry[2] for entry in heap]


# --- Вкладка «Повторы» -------------------------------------------------------


def find_repetitions(
    chapters: list[Chapter],
    *,
    window_size: int = 40,
    limit: int | None = None,
) -> RepetitionScan:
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

    ``limit`` ограничивает число ВОЗВРАЩАЕМЫХ записей (``None`` — без
    ограничения); подсчёт пар при этом не останавливается: ``total``
    в скане — точное число повторов по книге, а построения контекстов
    после лимита пропускаются. На книге с сотнями тысяч повторов прежняя
    версия строила все записи, и UI вставлял их все в таблицу.
    """
    repetitions: list[Repetition] = []
    total = 0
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

            total += 1
            if limit is not None and len(repetitions) >= limit:
                continue  # контекст дальше лимита не строим — только счёт
            pair_index = i + j
            start = max(0, i - 3)
            end = min(len(words), pair_index + 4)
            first_form, second_form = words[i], words[pair_index]
            marked = [
                f"[{token.upper()}]" if token in (first_form, second_form) else token
                for token in words[start:end]
            ]
            repetitions.append(
                Repetition(
                    chapter_title=chapter.title,
                    word=words[i],
                    context=" ".join(marked),
                )
            )
    return RepetitionScan(repetitions=tuple(repetitions), total=total)


# --- Вкладка «Герои» ---------------------------------------------------------
#
# Режимы подсчёта (бета-трека): legacy-подстрока, точное слово (границы
# словоформ) и точное слово с морфологией — лёгкий русский стемминг без
# словаря. Морфология нужна, чтобы «Сигнал/Сигнала/Сигналом» считались
# одним именем, но «Сигналка» — уже другим словом.

_RU_VOWELS = frozenset("аеиоуыэюя")
_RU_GERUND = (
    "авшись",
    "явшись",
    "авши",
    "явши",
    "ывшись",
    "ывши",
    "вшись",
    "вши",
    "ав",
    "яв",
    "ыв",
    "в",
)
_RU_REFLEXIVE = ("ся", "сь")
_RU_ADJECTIVAL = (
    "ими",
    "его",
    "ого",
    "ему",
    "ому",
    "ее",
    "ие",
    "ые",
    "ое",
    "ей",
    "ий",
    "ый",
    "ой",
    "ем",
    "им",
    "ым",
    "ом",
    "их",
    "ых",
    "ую",
    "юю",
    "ая",
    "яя",
    "ою",
    "ею",
)
_RU_PARTICIPLE = (
    "аем",
    "яем",
    "анн",
    "янн",
    "авш",
    "явш",
    "аущ",
    "яущ",
    "ащ",
    "ящ",
    "ивш",
    "ующ",
)
_RU_VERB_A = ("аете", "аешь", "ает", "ают", "аем")
_RU_VERB = (
    "ила",
    "ыла",
    "ена",
    "ейте",
    "уйте",
    "или",
    "ыли",
    "ило",
    "ыло",
    "ено",
    "ует",
    "уют",
    "ишь",
    "ешь",
    "ите",
    "ити",
    "ить",
    "ыть",
    "ят",
    "ит",
    "ет",
    "ют",
    "ей",
    "уй",
    "ил",
    "ыл",
    "им",
    "ым",
    "ен",
    "нно",
)
_RU_NOUN = (
    "иями",
    "ями",
    "ами",
    "иях",
    "иям",
    "ием",
    "ией",
    "ию",
    "ие",
    "ья",
    "ия",
    "ью",
    "ье",
    "еи",
    "ии",
    "ям",
    "ем",
    "ам",
    "ом",
    "ах",
    "ях",
    "ев",
    "ов",
    "ей",
    "ой",
    "ий",
    "а",
    "е",
    "и",
    "й",
    "о",
    "у",
    "ы",
    "ь",
    "ю",
    "я",
)


def _rv_start(word: str) -> int:
    """Начало RV-области: индекс после первого согласного после гласной."""
    for i in range(1, len(word)):
        if word[i - 1] in _RU_VOWELS and word[i] not in _RU_VOWELS:
            return i + 1
    return len(word)


def _strip_one(stem: str, endings: tuple[str, ...], rv_start: int) -> str:
    """Снять самое длинное окончание, целиком лежащее в RV-области."""
    best = ""
    for ending in endings:
        if (
            len(ending) > len(best)
            and stem.endswith(ending)
            and len(stem) - len(ending) >= rv_start
        ):
            best = ending
    return stem[: len(stem) - len(best)] if best else stem


@lru_cache(maxsize=20000)
def russian_stem(word: str) -> str:
    """Лёгкий русский стемминг без словаря (Snowball-подобные правила).

    Нормализует регистр и «ё»→«е», затем последовательно снимает деепричастия,
    возвратный суффикс, прилагательные (+причастия), глаголы, существительные,
    «ость», превосходную степень, удвоенное «нн» и мягкий знак — окончания
    обязаны лежать в RV-области, чтобы не ломать короткие слова («нос», «дом»).
    Не-кириллические слова возвращаются как есть (в нижнем регистре).

    Ограничения: без словаря — супплетивные формы («время/времена») и ряд
    окончаний («словами» к «слову» не приклеится) остаются разными основами;
    уменьшительные («сигналка» ≠ «сигнал») сознательно не склеиваются.
    Порядок шагов отдаёт приоритет существительным и прилагательным
    (цель применения — имена героев): глагольный шаг идёт только если
    существительный ничего не снял, а «прошедшее время на -л» с настоящим
    («работал»/«работает») не склеивается — без словаря «сигнал» и
    «работал» неразличимы по форме.
    """
    stem = word.lower().replace("ё", "е")
    if len(stem) <= 2 or not any("а" <= ch <= "я" for ch in stem):
        return stem
    rv = _rv_start(stem)
    stem = _strip_one(stem, _RU_GERUND, rv)
    stem = _strip_one(stem, _RU_REFLEXIVE, rv)
    before = stem
    stem = _strip_one(stem, _RU_ADJECTIVAL, rv)
    if stem != before:
        stem = _strip_one(stem, _RU_PARTICIPLE, rv)
    before = stem
    stem = _strip_one(stem, _RU_NOUN, rv)
    if stem == before:
        stem = _strip_one(stem, _RU_VERB_A, rv)
        if stem == before:
            stem = _strip_one(stem, _RU_VERB, rv)
    # Деривационный суффикс «ость/ост» снимается только в R2 (RV от RV).
    r2 = rv + _rv_start(stem[rv:]) if rv < len(stem) else len(stem)
    stem = _strip_one(stem, ("ость", "ост"), r2)
    stem = _strip_one(stem, ("ейше", "ейш"), rv)
    if stem.endswith("нн") and len(stem) - 1 >= rv:
        stem = stem[:-1]
    stem = stem.removesuffix("ь")
    return stem


_TOKEN_RE = re.compile(r"[a-zа-я0-9]+")


def _word_tokens(text: str) -> list[str]:
    """Словоформы текста: токены букв/цифр в нижнем регистре, «ё»→«е»."""
    return _TOKEN_RE.findall(text.lower().replace("ё", "е"))


MentionMode = Literal["substring", "exact", "morphology"]
MENTION_MODES = ("substring", "exact", "morphology")


def parse_names(value: str) -> list[str]:
    """Разбор поля «Имена (через запятую)» как в legacy UI."""
    return [name.strip() for name in value.split(",") if name.strip()]


def count_mentions(
    chapters: list[Chapter],
    names: list[str],
    mode: MentionMode = "substring",
    cancel_check: Callable[[], bool] | None = None,
) -> MentionTable:
    """Подсчёт упоминаний каждого имени по каждой главе.

    Режимы:
    - ``substring`` (legacy по умолчанию для совместимости): ``str.count``
      без границ слова — «Сигнал» найдётся и внутри «Сигнала»;
    - ``exact``: только целые словоформы (токены букв/цифр, без регистра,
      «ё»=«е»): «Сигналка» не засчитается, «СИГНАЛ» — да;
    - ``morphology``: как ``exact``, но сравнение по русской основе
      (:func:`russian_stem`): «Сигнала/Сигналом» = «Сигнал».

    Имена из нескольких слов («Анна Каренина») в точных режимах ищутся
    последовательностью словоформ подряд.

    ``cancel_check`` (как в папковом поиске): если вернёт True между
    главами — ``InterruptedError`` (фоновый воркер тогда просто выходит).
    """
    if mode not in MENTION_MODES:
        raise ValueError(f"Неизвестный режим подсчёта героев: {mode!r}")
    rows: list[MentionRow] = []
    if mode == "substring":
        for chapter in chapters:
            if cancel_check is not None and cancel_check():
                raise InterruptedError
            content_lower = chapter.content.lower()
            counts = tuple(content_lower.count(name.lower()) for name in names)
            rows.append(MentionRow(chapter_title=chapter.title, counts=counts))
        return MentionTable(names=tuple(names), rows=tuple(rows))

    def name_keys(name: str) -> tuple[str, ...]:
        tokens = _word_tokens(name)
        if mode == "morphology":
            return tuple(russian_stem(token) for token in tokens)
        return tuple(tokens)

    wanted = [name_keys(name) for name in names]
    for chapter in chapters:
        if cancel_check is not None and cancel_check():
            raise InterruptedError
        tokens = _word_tokens(chapter.content)
        if mode == "morphology":
            keys = [russian_stem(token) for token in tokens]
        else:
            keys = tokens
        counter = Counter(keys)
        row_counts: list[int] = []
        for key in wanted:
            if len(key) == 1:
                row_counts.append(counter.get(key[0], 0))
            elif key:
                size = len(key)
                row_counts.append(
                    sum(1 for i in range(len(keys) - size + 1) if tuple(keys[i : i + size]) == key)
                )
            else:
                row_counts.append(0)
        rows.append(MentionRow(chapter_title=chapter.title, counts=tuple(row_counts)))
    return MentionTable(names=tuple(names), rows=tuple(rows))


# --- Вкладка «Корректор» -----------------------------------------------------

DOUBLE_SPACE_LABEL = "Двойной пробел"
SPACE_BEFORE_PUNCT_LABEL = "Пробел перед знаком"
MISSING_SPACE_LABEL = "Слитно знаки"

_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([.,:;!?])")
_MISSING_SPACE_RE = re.compile(r"([.,:;!?])([а-яА-Яa-zA-Z])")


def proofread(text: str, *, limit: int | None = None) -> ProofreadScan:
    """Построчная проверка трёх правил оформления, как в legacy.

    По каждому непустому полю строки — не более одного замечания на правило:
    двойные пробелы, пробел перед знаком препинания, отсутствие пробела
    после знака перед буквой. Контекст — вся строка с помеченным местом
    (правила 2–3 метят только первое вхождение — как нашла регулярка;
    legacy заменял все одинаковые подстроки). Пустые строки пропускаются.

    ``limit`` ограничивает число ВОЗВРАЩАЕМЫХ замечаний (``None`` — без
    ограничения); скан при этом не останавливается: ``total`` в результате
    — точное число замечаний по всему тексту, а строки-контексты после
    лимита не строятся.
    """
    issues: list[ProofreadIssue] = []
    total = 0

    def record(issue: ProofreadIssue) -> None:
        nonlocal total
        total += 1
        if limit is None or len(issues) < limit:
            issues.append(issue)

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue

        if "  " in line:
            record(
                ProofreadIssue(
                    DOUBLE_SPACE_LABEL,
                    line.replace("  ", "[__]"),
                    line_number,
                )
            )

        found = _SPACE_BEFORE_PUNCT_RE.search(line)
        if found:
            record(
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
            record(
                ProofreadIssue(
                    MISSING_SPACE_LABEL,
                    line.replace(found.group(0), f"{found.group(1)}|{found.group(2)}", 1),
                    line_number,
                )
            )
    return ProofreadScan(issues=tuple(issues), total=total)
