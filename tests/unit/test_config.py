"""ConfigManager: дефолты, персистентность, закладки, битый JSON."""

import json

from book_analyzer.config import ConfigManager


def test_defaults_created_on_first_run(tmp_path):
    path = tmp_path / "config.json"
    manager = ConfigManager(path)
    assert path.exists()
    assert manager.get("keyword") == "глава"
    assert manager.get("current_theme") == "Dark"
    assert manager.get("font_family") == "Literata"  # встроенная гарнитура
    assert manager.get("font_size") == 14
    assert manager.get("line_spacing") == 120
    assert manager.get("reading_mode") == "chapters"
    assert manager.get("recent_books") == []
    assert manager.get("last_book") is None
    assert manager.get("book_typography") == {}
    assert manager.get("book_meta") == {}
    assert manager.get("bookmarks") == {}


def test_set_persists_and_reloads(tmp_path):
    path = tmp_path / "config.json"
    ConfigManager(path).set("keyword", "chapter")
    assert ConfigManager(path).get("keyword") == "chapter"


def test_existing_values_merge_over_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"font_size": 20}), encoding="utf-8")
    manager = ConfigManager(path)
    assert manager.get("font_size") == 20
    assert manager.get("keyword") == "глава"


def test_corrupted_json_falls_back_to_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{ не json", encoding="utf-8")
    manager = ConfigManager(path)
    assert manager.get("keyword") == "глава"


def test_bookmark_roundtrip(tmp_path):
    path = tmp_path / "config.json"
    manager = ConfigManager(path)
    assert manager.get_bookmark("C:/books/a.txt") is None
    manager.save_bookmark("C:/books/a.txt", 3, 0.25)
    reloaded = ConfigManager(path)
    assert reloaded.get_bookmark("C:/books/a.txt") == {"chapter": 3, "yview": 0.25}


def test_unknown_theme_falls_back_to_dark(tmp_path):
    manager = ConfigManager(tmp_path / "config.json")
    manager.set("current_theme", "Несуществующая")
    assert manager.get_colors()["bg_main"] == "#2b2b2b"  # Dark


def test_default_config_path_per_platform(tmp_path, monkeypatch):
    import sys

    from book_analyzer.config import default_config_path

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert default_config_path() == tmp_path / "appdata" / "BookAnalyzer" / "config.json"

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert default_config_path() == tmp_path / "xdg" / "BookAnalyzer" / "config.json"

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert default_config_path() == (
        tmp_path / "home" / "Library" / "Application Support" / "BookAnalyzer" / "config.json"
    )


def test_legacy_config_migrates_once(tmp_path, monkeypatch):
    import sys

    from book_analyzer.config import resolve_config_path

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.json").write_text(
        json.dumps({"bookmarks": {"a.txt": {"chapter": 2, "yview": 0.5}}}),
        encoding="utf-8",
    )

    target = resolve_config_path()
    assert target == tmp_path / "xdg" / "BookAnalyzer" / "config.json"
    assert json.loads(target.read_text(encoding="utf-8"))["bookmarks"] == {
        "a.txt": {"chapter": 2, "yview": 0.5}
    }

    # Второй вызов не перезаписывает уже существующий платформенный конфиг.
    target.write_text(json.dumps({"keyword": "chapter"}), encoding="utf-8")
    assert resolve_config_path() == target
    assert json.loads(target.read_text(encoding="utf-8")) == {"keyword": "chapter"}


def test_set_many_updates_and_persists(tmp_path):
    path = tmp_path / "config.json"
    manager = ConfigManager(path)
    manager.set_many({"keyword": "chapter", "current_theme": "Sepia", "font_size": 18})
    reloaded = ConfigManager(path)
    assert reloaded.get("keyword") == "chapter"
    assert reloaded.get("current_theme") == "Sepia"
    assert reloaded.get("font_size") == 18
    assert reloaded.get("font_family") == "Literata"  # дефолт не задет


def test_fonts_dir_next_to_config(tmp_path):
    manager = ConfigManager(tmp_path / "config.json")
    assert manager.fonts_dir == tmp_path / "fonts"
    assert manager.annotations_path == tmp_path / "annotations.json"


def test_book_typography_roundtrip_merges(tmp_path):
    path = tmp_path / "config.json"
    manager = ConfigManager(path)
    assert manager.get_book_typography("books/a.txt") is None
    assert manager.get_book_typography(None) is None

    manager.set_book_typography("books/a.txt", {"font_size": 20})
    merged = manager.set_book_typography("books/a.txt", {"line_spacing": 150})

    assert merged == {"font_size": 20, "line_spacing": 150}
    assert ConfigManager(path).get_book_typography("books/a.txt") == merged
    assert ConfigManager(path).get_book_typography("books/b.txt") is None


def test_get_keywords_list_and_legacy_migration(tmp_path):
    config = ConfigManager(tmp_path / "config.json")
    assert config.get_keywords() == ["глава"]  # дефолт

    # Legacy-строка через запятую/точку с запятой мигрирует на лету.
    config.set("keywords", [])
    config.set("keyword", "глава, часть; книга")
    assert config.get_keywords() == ["глава", "часть", "книга"]

    # Список важнее legacy-строки; set_keywords пишет оба представления.
    config.set_keywords(["chapter", "part"])
    assert config.get_keywords() == ["chapter", "part"]
    assert config.get("keyword") == "chapter, part"

    config.set_keywords(["", "  "])
    assert config.get_keywords() == ["глава"]


def test_chapter_options_mode_validation(tmp_path):
    config = ConfigManager(tmp_path / "config.json")
    config.set_many({"toc_mode": "blank", "toc_regex": "^Глава"})
    options = config.chapter_options()
    assert options == {
        "keyword": ["глава"],
        "mode": "blank",
        "pattern": "^Глава",
    }
    config.set_many({"toc_mode": "не-режим", "toc_regex": ""})
    options = config.chapter_options()
    assert options["mode"] == "auto"
    assert options["pattern"] is None


def test_corrupt_theme_type_falls_back_to_dark(tmp_path):
    # Hardening (бета): нестроковая/нехешируемая тема не должна ронять get_colors.
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"current_theme": ["Dark"]}), encoding="utf-8")
    manager = ConfigManager(path)
    assert manager.get_colors()  # не упал
    path.write_text(json.dumps({"current_theme": 42}), encoding="utf-8")
    assert ConfigManager(path).get_colors()


def test_corrupt_bookmark_entry_ignored(tmp_path):
    # Hardening (бета): битый тип записи закладки — как «закладки нет»,
    # вызывающие делают bookmark.get(...) и не должны падать.
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"bookmarks": {"/x.txt": "oops", "/y.txt": 42}}), encoding="utf-8"
    )
    manager = ConfigManager(path)
    assert manager.get_bookmark("/x.txt") is None
    assert manager.get_bookmark("/y.txt") is None


def test_old_minimal_config_upgrades_with_defaults(tmp_path):
    # Апгрейд: конфиг старой версии (только legacy-ключи) — значения
    # пользователя целы, недостающие ключи заполнены дефолтами.
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"keyword": "chapter, part", "font_size": 20}), encoding="utf-8"
    )
    manager = ConfigManager(path)
    assert manager.get_keywords() == ["chapter", "part"]  # legacy-строка мигрировала
    assert manager.get("font_size") == 20  # пользовательское значение сохранено
    assert manager.get("current_theme") == "Dark"  # новый ключ получил дефолт
    assert manager.get("reading_mode") == "chapters"
