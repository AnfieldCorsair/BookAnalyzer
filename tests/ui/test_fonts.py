"""Шрифты: встроенные семейства, импорт пользовательских, панель «Aa»."""

import shutil

import pytest

from book_analyzer.ui import fonts as font_registry
from book_analyzer.ui.fonts import bundled_fonts_dir, iter_font_files
from book_analyzer.ui.settings_dialog import SettingsDialog


def test_bundled_fonts_present_and_registered(qapp, config):
    files = iter_font_files(bundled_fonts_dir())
    assert {p.name for p in files} >= {
        "Literata.ttf",
        "Literata-Italic.ttf",
        "PTSerif-Regular.ttf",
        "PTSerif-Bold.ttf",
    }
    font_registry.ensure_fonts_registered(config)
    families = font_registry.font_families()
    assert "Literata" in families
    assert "PT Serif" in families
    # Встроенные — первыми в списке выбора.
    assert families[:2] == ["Literata", "PT Serif"]


def test_interface_font_applied_on_registration(qapp, config):
    # Интерфейс — встроенная Literata вместо системного шрифта Qt:
    # регистрация шрифтов ставит семейство приложению целиком.
    previous = qapp.font()
    try:
        font_registry.ensure_fonts_registered(config)
        assert font_registry.INTERFACE_FONT_FAMILY == "Literata"
        assert qapp.font().family() == "Literata"
    finally:
        qapp.setFont(previous)


def test_import_font_file_copies_and_registers(qapp, config):
    source = bundled_fonts_dir() / "PTSerif-Regular.ttf"
    families = font_registry.import_font_file(source, config.fonts_dir)
    assert families == ["PT Serif"]
    assert (config.fonts_dir / "PTSerif-Regular.ttf").is_file()


def test_import_rejects_non_font_and_missing(qapp, config, tmp_path):
    bogus = tmp_path / "notes.txt"
    bogus.write_text("не шрифт", encoding="utf-8")
    with pytest.raises(ValueError):
        font_registry.import_font_file(bogus, config.fonts_dir)
    with pytest.raises(ValueError):
        font_registry.import_font_file(tmp_path / "missing.ttf", config.fonts_dir)


def test_settings_font_combo_lists_bundled_and_system(qtbot, config):
    dialog = SettingsDialog(config)
    qtbot.addWidget(dialog)
    texts = [
        dialog.font_combo.itemText(i) for i in range(dialog.font_combo.count())
    ]
    assert "Literata" in texts
    assert "PT Serif" in texts
    assert dialog.font_combo.currentText() == "Literata"  # дефолт конфига


def test_settings_keeps_unavailable_configured_font(qtbot, config):
    config.set("font_family", "NoSuchFamilyXYZ")
    dialog = SettingsDialog(config)
    qtbot.addWidget(dialog)
    assert dialog.font_combo.currentText() == "NoSuchFamilyXYZ"


def test_settings_import_font_file_refreshes_combo(qtbot, config, tmp_path):
    dialog = SettingsDialog(config)
    qtbot.addWidget(dialog)
    source = tmp_path / "PTSerif-Regular.ttf"
    shutil.copyfile(bundled_fonts_dir() / "PTSerif-Regular.ttf", source)

    families = dialog.add_custom_font_file(source)

    assert families == ["PT Serif"]
    assert dialog.font_combo.currentText() == "PT Serif"
    assert (config.fonts_dir / "PTSerif-Regular.ttf").is_file()


def test_aa_panel_toggles_and_applies_live(qtbot, loaded_window, config):
    reader = loaded_window.open_reader()
    assert reader is not None
    qtbot.addWidget(reader)
    assert not reader.typography_panel.isVisible()

    reader.typography_button.click()
    assert reader.typography_panel.isVisible()

    reader.typography_size_slider.setValue(22)
    assert reader.text_area.font().pointSize() == 22
    assert config.get("font_size") == 22

    reader.typography_line_spacing_spin.setValue(150)
    document = reader.text_area.document()
    assert document.firstBlock().blockFormat().lineHeight() == pytest.approx(150.0)
    assert config.get("line_spacing") == 150

    # Интервал переживает смену главы (setPlainText сбрасывает форматирование).
    reader.load_chapter(1)
    assert document.firstBlock().blockFormat().lineHeight() == pytest.approx(150.0)

    index = reader.typography_font_combo.findText("PT Serif")
    assert index >= 0
    reader.typography_font_combo.setCurrentIndex(index)
    assert reader.text_area.font().family() == "PT Serif"
    assert config.get("font_family") == "PT Serif"


def test_aa_panel_theme_switch_persists(qtbot, loaded_window, config):
    reader = loaded_window.open_reader()
    assert reader is not None
    qtbot.addWidget(reader)

    reader.typography_theme_combo.setCurrentText("Sepia")

    assert config.get("current_theme") == "Sepia"
    assert "#f4ecd8" in reader.styleSheet()  # bg_main Sepia


def test_reader_default_spacing_from_config(config, loaded_window):
    config.set("line_spacing", 140)
    reader = loaded_window.open_reader()
    assert reader is not None
    document = reader.text_area.document()
    assert document.firstBlock().blockFormat().lineHeight() == pytest.approx(140.0)
