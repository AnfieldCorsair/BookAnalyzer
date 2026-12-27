"""Лаборатория текста: паритет со всеми шестью legacy-вкладками."""

import pytest

from book_analyzer.core import (
    STOP_WORDS,
    Chapter,
    count_mentions,
    dialogue_balance,
    find_repetitions,
    longest_sentences,
    parse_names,
    proofread,
    russian_stem,
    sentence_preview,
    top_words,
    water_and_top_words,
    water_level,
    water_percentage,
)

# --- Общие данные ------------------------------------------------------------


def test_stop_words_deduplicated():
    # В legacy-множестве 88 литералов со дублями «что» и «как» → 86 уникальных.
    assert len(STOP_WORDS) == 86
    assert "что" in STOP_WORDS and "как" in STOP_WORDS


# --- Вкладка «Общее» ----------------------------------------------------------


def test_dialogue_balance_counts_dash_lines_and_quotes():
    text = "Авторский текст здесь\n- Привет мир"
    balance = dialogue_balance(text)
    # «- Привет мир» = 12 символов, кавычек нет.
    assert balance.dialogue_chars == 12
    assert balance.total_chars == len(text)
    assert balance.dialogue_percent == pytest.approx(12 / len(text) * 100)
    assert balance.author_percent == pytest.approx(100 - 12 / len(text) * 100)


def test_dialogue_balance_quotes_without_dash():
    balance = dialogue_balance("Он сказал «да» громко")
    assert balance.dialogue_chars == len("«да»")  # 4


def test_dialogue_balance_dash_quote_line_counted_once():
    # Регрессия cleanup: legacy прибавлял кавычки к тире-строке второй раз,
    # процент диалогов превышал 100%. Строка теперь считается один раз.
    balance = dialogue_balance("- «да»")
    assert balance.dialogue_chars == len("- «да»")  # 6, без повторных кавычек
    assert balance.dialogue_percent == pytest.approx(100.0)
    assert balance.author_percent == pytest.approx(0.0)


def test_dialogue_balance_empty_text():
    balance = dialogue_balance("")
    assert balance.dialogue_percent == 0
    assert balance.author_percent == 100


def test_water_percentage_and_levels():
    # стоп-слова: и, в, на → 3 из 5 слов.
    assert water_percentage("и в на кот пёс") == pytest.approx(60.0)
    assert water_level(60.0).startswith("Текст пересушен")
    assert water_level(35.0) == "Многовато воды (30-40%)"
    assert water_level(30.0) == "Норма (до 30%)"  # порог строгий: > 30
    assert water_level(0.0) == "Норма (до 30%)"
    assert water_percentage("") == 0.0


# --- Вкладка «Слова» ----------------------------------------------------------


def test_top_words_values_and_order():
    result = top_words("кот кот и в на пёс длинноеслово 123 a")
    # «и/в/на» — стоп-слова, «a» — длина 1, «123» — число.
    assert [(w.word, w.count) for w in result] == [
        ("кот", 2),
        ("пёс", 1),
        ("длинноеслово", 1),
    ]


def test_top_words_limit():
    text = " ".join(f"слово{i}" for i in range(10))
    assert len(top_words(text, limit=3)) == 3


# --- Вкладка «Предложения» ----------------------------------------------------


def test_longest_sentences_filters_and_sorts():
    chapters = [
        Chapter(
            "Глава 1",
            "Коротко. Это очень длинное предложение которое точно пройдёт фильтр.",
        ),
        Chapter(
            "Глава 2",
            "Ещё одно длинное предложение для проверки сортировки по словам здесь. "
            "Заголовок раздела:",
        ),
    ]
    result = longest_sentences(chapters)
    # «Коротко.» отсечено (<=15 символов), «Заголовок раздела:» — на «:».
    assert [s.chapter_title for s in result] == ["Глава 2", "Глава 1"]
    assert result[1].word_count == len(["Это", "очень", "длинное", "предложение", "которое", "точно", "пройдёт", "фильтр."])


def test_sentence_preview_truncates_at_60():
    long = "а" * 61
    assert sentence_preview(long) == "а" * 60 + "..."
    assert sentence_preview("короткое") == "короткое"
    assert sentence_preview("б" * 60) == "б" * 60  # ровно 60 — без «...»


# --- Вкладка «Повторы» --------------------------------------------------------


def test_find_repetitions_context_and_highlight():
    chapters = [Chapter("Глава 1", "мама мыла раму мама сушила раму мыла")]
    result = find_repetitions(chapters)
    assert result.total == 3 and not result.truncated
    assert [(r.word, r.context) for r in result.repetitions] == [
        ("мама", "[МАМА] мыла раму [МАМА] сушила раму мыла"),
        ("мыла", "мама [МЫЛА] раму мама сушила раму [МЫЛА]"),
        ("раму", "мама мыла [РАМУ] мама сушила [РАМУ] мыла"),
    ]


def test_find_repetitions_skips_stop_and_short_words():
    chapters = [Chapter("Глава 1", "и и и кот кот")]
    scan = find_repetitions(chapters)
    assert scan.repetitions == () and scan.total == 0


def test_find_repetitions_window_boundary():
    # Повтор на расстоянии 39 — найден, на 40 — уже за окном (1..39).
    filler = [f"f{i}" for i in range(38)]  # все короче 4 символов — пропуск
    near = [Chapter("Глава 1", " ".join(["длинное", *filler, "длинное"]))]
    assert find_repetitions(near).total == 1

    far_filler = [f"f{i}" for i in range(39)]
    far = [Chapter("Глава 1", " ".join(["длинное", *far_filler, "длинное"]))]
    assert find_repetitions(far).total == 0


# --- Вкладка «Герои» ----------------------------------------------------------


def test_parse_names():
    assert parse_names(" Химик , , Сигнал ,") == ["Химик", "Сигнал"]
    assert parse_names("") == []
    assert parse_names("Химик, Сигнал") == ["Химик", "Сигнал"]


def test_count_mentions_substring_semantics():
    chapters = [
        Chapter("Глава 1", "Химик пришёл. Сигнал и химик ушёл."),
        Chapter("Глава 2", "Сигнала не было, сигнал дважды сигнал."),
    ]
    table = count_mentions(chapters, ["Химик", "Сигнал"])
    assert table.names == ("Химик", "Сигнал")
    # Legacy: подстрочный count() — «Сигнал» находится и внутри «Сигнала».
    assert table.rows[0].counts == (2, 1)
    assert table.rows[1].counts == (0, 3)


def test_count_mentions_no_names():
    table = count_mentions([Chapter("Глава 1", "текст")], [])
    assert table.rows[0].counts == ()


@pytest.mark.parametrize(
    "forms",
    [
        ["сигнал", "сигнала", "сигналом", "сигналы", "сигнале", "сигналу"],
        ["химик", "химика", "химиком", "химики", "химике"],
        ["машина", "машины", "машиной", "машине", "машинами", "машин"],
        ["красивый", "красивая", "красивые", "красивого", "красивой"],
        ["ночь", "ночи", "ночью", "ночей"],
        ["дом", "дома", "дому", "домом", "домов"],
        ["нос", "носа", "носу", "носом"],
        ["финал", "финала", "финалом", "финалы"],
        ["вокзал", "вокзала", "вокзале"],
        ["ещё", "еще"],
    ],
)
def test_russian_stem_unifies_word_forms(forms):
    stems = {russian_stem(form) for form in forms}
    assert len(stems) == 1, {form: russian_stem(form) for form in forms}


def test_russian_stem_keeps_diminutive_separate():
    # «Сигналка» — другое слово, приклеиваться к «сигнал» не должна.
    assert russian_stem("сигналка") != russian_stem("сигнал")


def test_russian_stem_non_cyrillic_untouched_except_case():
    assert russian_stem("John") == "john"
    assert russian_stem("JOHN") == "john"


def test_count_mentions_exact_mode_word_boundaries():
    chapters = [
        Chapter("Глава 1", "Сигнал и сигналка. СИГНАЛ снова сигнал."),
        Chapter("Глава 2", "Сигнала не было."),
    ]
    table = count_mentions(chapters, ["Сигнал"], mode="exact")
    # Целое слово «сигнал» (регистр не важен), «сигналка» и «сигнала» — мимо.
    assert table.rows[0].counts == (3,)
    assert table.rows[1].counts == (0,)


def test_count_mentions_morphology_mode_unifies_forms():
    chapters = [
        Chapter("Глава 1", "Сигнал и сигналка. Сигнала не было, сигналом нашли."),
        Chapter("Глава 2", "Сигналы пропали."),
    ]
    table = count_mentions(chapters, ["Сигнал"], mode="morphology")
    assert table.rows[0].counts == (3,)
    assert table.rows[1].counts == (1,)


def test_count_mentions_multiword_name_in_exact_modes():
    chapters = [Chapter("Глава 1", "Анна Каренина ушла. Анна пришла.")]
    for mode in ("exact", "morphology"):
        table = count_mentions(chapters, ["Анна Каренина", "Анна"], mode=mode)
        assert table.rows[0].counts == (1, 2), mode


def test_count_mentions_unknown_mode_rejected():
    with pytest.raises(ValueError):
        count_mentions([Chapter("Глава 1", "текст")], ["Сигнал"], mode="stem-ish")


# --- Вкладка «Корректор» ------------------------------------------------------


def test_proofread_three_rules_one_issue_each():
    scan = proofread("Привет  мир ,как дела.")
    assert scan.total == 3 and not scan.truncated
    assert [(i.kind, i.context, i.line_number) for i in scan.issues] == [
        ("Двойной пробел", "Привет[__]мир ,как дела.", 1),
        ("Пробел перед знаком", "Привет  мир[_],как дела.", 1),
        ("Слитно знаки", "Привет  мир ,|как дела.", 1),
    ]


def test_proofread_clean_and_blank_lines():
    assert proofread("Всё оформлено правильно.\n\n\nВторой абзац.").total == 0
    scan = proofread("\n\nОшибка  здесь.")
    assert [(i.kind, i.line_number) for i in scan.issues] == [("Двойной пробел", 3)]


def test_find_repetitions_highlight_is_token_based():
    # Регрессия cleanup: legacy-подсветка str.replace задевала подстроки
    # («мама» внутри «мамаша») и пропускала второе вхождение другого регистра.
    chapters = [Chapter("Глава 1", "Мама мыла мамаша мама")]
    result = find_repetitions(chapters).repetitions
    assert result[0].word == "Мама"
    assert result[0].context == "[МАМА] мыла мамаша [МАМА]"


def test_find_repetitions_matches_naive_reference():
    # Дифференциальный тест оптимизированного поиска (bisect по позициям)
    # против прямого перебора окна — тот же порядок и контекст.
    import random

    def naive(chapters):
        import re

        from book_analyzer.core import STOP_WORDS as stops

        out = []
        for ch in chapters:
            words = re.findall(r"\w+", ch.content)
            lowered = [w.lower() for w in words]
            for i, wl in enumerate(lowered):
                if wl in stops or len(wl) < 4:
                    continue
                for j in range(1, 40):
                    if i + j >= len(lowered):
                        break
                    if wl == lowered[i + j]:
                        start, end = max(0, i - 3), min(len(words), i + j + 4)
                        forms = {words[i], words[i + j]}
                        marked = [
                            f"[{w.upper()}]" if w in forms else w
                            for w in words[start:end]
                        ]
                        out.append((ch.title, words[i], " ".join(marked)))
                        break
        return out

    rng = random.Random(42)
    pool = ["мама", "мыла", "раму", "сушила", "кот", "слово", "длинное", "и", "в"]
    for _ in range(60):
        chapters = [
            Chapter(
                f"Глава {n}",
                " ".join(rng.choice(pool) for _ in range(rng.randint(0, 60))),
            )
            for n in range(1, 4)
        ]
        got = [
            (r.chapter_title, r.word, r.context)
            for r in find_repetitions(chapters).repetitions
        ]
        assert got == naive(chapters)


def test_proofread_numbers_are_not_flagged():
    assert proofread("Значение 1.2 готово к работе.").total == 0


def test_proofread_marks_only_first_occurrence():
    # Регрессия cleanup: legacy заменял в контексте все одинаковые подстроки,
    # хотя правило нашло только первое вхождение.
    issues = proofread("слово ,слово ,ещё").issues
    by_kind = {i.kind: i.context for i in issues}
    assert by_kind["Пробел перед знаком"] == "слово[_],слово ,ещё"
    assert by_kind["Слитно знаки"] == "слово ,|слово ,ещё"


# --- Потолки сканов и один проход токенизации (rc1-fix-2, P0-5/perf #1-2) ----


def test_water_and_top_words_matches_standalone_functions():
    texts = [
        "",
        "и в на кот пёс",
        "Кот кот КОТ и в наfield длиной10 123 a сигнал сигнал",
        "раз " * 500 + "и " * 300 + "два " * 499,
    ]
    for text in texts:
        percent, top = water_and_top_words(text)
        assert percent == pytest.approx(water_percentage(text))
        assert top == top_words(text)
        percent0, top0 = water_and_top_words(text, limit=0)
        assert percent0 == pytest.approx(water_percentage(text))
        assert top0 == []


def test_longest_sentences_heap_matches_stable_sort_on_ties():
    # Много предложений равной длины: порядок при равных word_count —
    # порядок появления в книге (прежняя стабильная сортировка).
    from book_analyzer.core.analysis import _LETTER_RE, _SENTENCE_SPLIT_RE
    from book_analyzer.core.models import SentenceInfo

    def naive(chapters, limit):
        found = []
        for chapter in chapters:
            for raw in _SENTENCE_SPLIT_RE.split(chapter.content):
                s = raw.strip()
                if len(s) > 15 and _LETTER_RE.search(s) and not s.endswith(":"):
                    found.append(SentenceInfo(len(s.split()), chapter.title, s))
        found.sort(key=lambda item: item.word_count, reverse=True)
        return found[:limit]

    chapters = [
        Chapter(
            "Глава",
            " ".join(
                f"слово{i} " + " ".join(["длинное"] * (i % 5 + 2)) + "."
                for i in range(120)
            ),
        )
    ]
    for limit in (1, 7, 50, 500):
        assert longest_sentences(chapters, limit) == naive(chapters, limit)
    assert longest_sentences(chapters, limit=0) == []


def test_find_repetitions_limit_returns_prefix_and_exact_total():
    text = " ".join(["мама", "мыла"] * 60)  # у каждого слова — повторы вплотную
    chapters = [Chapter("Глава 1", text)]
    full = find_repetitions(chapters)
    assert full.total == len(full.repetitions) > 5
    limited = find_repetitions(chapters, limit=3)
    assert limited.total == full.total
    assert limited.repetitions == full.repetitions[:3]
    assert limited.truncated
    zero = find_repetitions(chapters, limit=0)
    assert zero.repetitions == () and zero.total == full.total and zero.truncated


def test_proofread_limit_returns_prefix_and_exact_total():
    text = "\n".join("строка  с двойным пробелом" for _ in range(25))
    full = proofread(text)
    assert full.total == 25
    limited = proofread(text, limit=10)
    assert limited.total == 25
    assert limited.issues == full.issues[:10]
    assert limited.truncated
    assert [issue.line_number for issue in limited.issues] == list(range(1, 11))
