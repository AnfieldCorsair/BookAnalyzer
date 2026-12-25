"""ConfigManager: дефолты, персистентность, закладки, битый JSON."""

import json

from book_analyzer.config import ConfigManager


def test_defaults_created_on_first_run(tmp_path):
    path = tmp_path / "config.json"
    manager = ConfigManager(path)
    assert path.exists()
    assert manager.get("keyword") == "глава"
    assert manager.get("current_theme") == "Dark"
    assert manager.get("font_family") == "Georgia"
    assert manager.get("font_size") == 14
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
