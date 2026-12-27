"""Шрифты: встроенные семейства, импорт пользовательских, панель «Aa»."""

import shutil
import struct

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QComboBox

import book_analyzer.ui.settings_dialog as settings_module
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
    assert reader.text_area.font().pointSize() == 22  # живой рендер — сразу
    assert config.get("font_size") != 22  # запись — отложена дебаунсом (P0-7)
    reader._flush_pending_settings()

    assert config.get("font_size") == 22

    reader.typography_line_spacing_spin.setValue(150)
    reader._flush_pending_settings()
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


# --- превью семейств в комбобоксах (#57) --------------------------------------


def test_combo_font_previews_use_item_families(qtbot):
    combo = QComboBox()
    qtbot.addWidget(combo)
    combo.addItems(["Literata", "PT Serif"])
    font_registry.set_combo_font_previews(combo)
    for index in range(combo.count()):
        preview = combo.itemData(index, Qt.ItemDataRole.FontRole)
        assert isinstance(preview, QFont)
        assert preview.family() == combo.itemText(index)


def test_settings_and_reader_combos_have_previews(qtbot, config, loaded_window):
    dialog = SettingsDialog(config)
    qtbot.addWidget(dialog)
    first = dialog.font_combo.itemData(0, Qt.ItemDataRole.FontRole)
    assert isinstance(first, QFont)
    assert first.family() == dialog.font_combo.itemText(0)

    reader = loaded_window.open_reader()
    assert reader is not None
    combo = reader.typography_font_combo
    preview = combo.itemData(0, Qt.ItemDataRole.FontRole)
    assert isinstance(preview, QFont)
    assert preview.family() == combo.itemText(0)


# --- кириллица в cmap (#57) ----------------------------------------------------


def _synthetic_font(segments) -> bytes:
    """Минимальный sfnt с cmap формата 4 (сегменты start..end, idRangeOffset=0)."""
    seg_count = len(segments) + 1  # завершающий сегмент 0xFFFF
    ends = [end for _start, end, _delta in segments] + [0xFFFF]
    starts = [start for start, _end, _delta in segments] + [0xFFFF]
    deltas = [delta for _start, _end, delta in segments] + [1]

    def words(values, fmt=">H"):
        return b"".join(struct.pack(fmt, value) for value in values)

    subtable = struct.pack(">HHHHHHH", 4, 0, 0, seg_count * 2, 0, 0, 0)
    subtable += words(ends) + struct.pack(">H", 0)  # reservedPad
    subtable += words(starts) + words(deltas, ">h") + words([0] * seg_count)
    cmap = struct.pack(">HH", 0, 1) + struct.pack(">HHI", 3, 1, 12) + subtable
    header = struct.pack(">IHHHH", 0x00010000, 1, 0, 0, 0)
    record = b"cmap" + struct.pack(">III", 0, 12 + 16, len(cmap))
    return header + record + cmap


def test_cmap_bundled_fonts_support_cyrillic():
    for path in iter_font_files(bundled_fonts_dir()):
        assert font_registry.font_supports_cyrillic(path), path.name


def test_cmap_latin_only_font_has_no_cyrillic(tmp_path):
    latin_only = tmp_path / "latin.ttf"
    latin_only.write_bytes(_synthetic_font([(0x41, 0x5A, 1 - 0x41)]))  # A–Z
    assert font_registry.font_supports_cyrillic(latin_only) is False


def test_cmap_synthetic_cyrillic_font_detected(tmp_path):
    cyrillic = tmp_path / "cyr.ttf"
    cyrillic.write_bytes(
        _synthetic_font(
            [
                (0x410, 0x42F, 1 - 0x410),  # А–Я
                (0x430, 0x44F, 1 - 0x430),  # а–я
            ]
        )
    )
    assert font_registry.font_supports_cyrillic(cyrillic) is True


def test_cmap_unreadable_file_does_not_block(tmp_path):
    junk = tmp_path / "junk.ttf"
    junk.write_bytes("это вообще не шрифт".encode())
    assert font_registry.font_supports_cyrillic(junk) is True  # не предупреждаем ложно
    assert font_registry.font_supports_cyrillic(tmp_path / "missing.ttf") is True


def test_import_warns_when_font_lacks_cyrillic(qtbot, config, tmp_path, monkeypatch):
    dialog = SettingsDialog(config)
    qtbot.addWidget(dialog)
    source = tmp_path / "PTSerif-Regular.ttf"
    shutil.copyfile(bundled_fonts_dir() / "PTSerif-Regular.ttf", source)

    monkeypatch.setattr(settings_module, "font_supports_cyrillic", lambda path: False)
    warnings = []

    class _FakeMessageBox:
        @staticmethod
        def warning(*args, **kwargs):
            warnings.append(args)

    monkeypatch.setattr(settings_module, "QMessageBox", _FakeMessageBox)
    families = dialog.add_custom_font_file(source)

    assert families == ["PT Serif"]  # импорт всё равно состоялся
    assert len(warnings) == 1
    assert "кириллиц" in warnings[0][2]


def test_import_silent_when_font_has_cyrillic(qtbot, config, tmp_path, monkeypatch):
    dialog = SettingsDialog(config)
    qtbot.addWidget(dialog)
    source = tmp_path / "PTSerif-Regular.ttf"
    shutil.copyfile(bundled_fonts_dir() / "PTSerif-Regular.ttf", source)

    warnings = []

    class _FakeMessageBox:
        @staticmethod
        def warning(*args, **kwargs):
            warnings.append(args)

    monkeypatch.setattr(settings_module, "QMessageBox", _FakeMessageBox)
    dialog.add_custom_font_file(source)
    assert warnings == []


# --- размер шрифта интерфейса (#57) --------------------------------------------


def test_ensure_registered_applies_interface_size(qapp, config):
    previous = qapp.font()
    try:
        config.set("interface_font_size", 21)
        font_registry.ensure_fonts_registered(config)
        assert qapp.font().family() == "Literata"
        assert qapp.font().pointSize() == 21
    finally:
        qapp.setFont(previous)


def test_interface_font_size_setting_roundtrip(qtbot, qapp, config):
    previous = qapp.font()
    try:
        config.set("interface_font_size", 18)
        dialog = SettingsDialog(config)
        qtbot.addWidget(dialog)
        assert dialog.interface_font_size_spin.value() == 18

        dialog.interface_font_size_spin.setValue(9)
        dialog.save_and_apply()
        assert config.get("interface_font_size") == 9
        assert qapp.font().pointSize() == 9  # применён сразу, без перезапуска
    finally:
        qapp.setFont(previous)


def test_interface_font_size_zero_means_system(qtbot, qapp, config):
    previous = qapp.font()
    try:
        dialog = SettingsDialog(config)
        qtbot.addWidget(dialog)
        assert dialog.interface_font_size_spin.value() == 0
        dialog.interface_font_size_spin.setValue(15)
        dialog.interface_font_size_spin.setValue(0)
        dialog.save_and_apply()
        assert config.get("interface_font_size") == 0
        # Размер не задан: apply не меняет системный (остался прежний).
        assert qapp.font().pointSize() == previous.pointSize()
    finally:
        qapp.setFont(previous)


def test_settings_save_failure_warns_and_stays_open(qtbot, config, monkeypatch):
    # rc1-fix-1: ошибка записи конфига в настройках — предупреждение, диалог не закрывается.
    from PySide6.QtWidgets import QDialog

    dialog = SettingsDialog(config)
    qtbot.addWidget(dialog)

    def failing_save():
        config.last_save_error = "disk full"
        return False

    monkeypatch.setattr(config, "save_config", failing_save)
    warnings = []

    class _FakeMessageBox:
        @staticmethod
        def warning(*args, **kwargs):
            warnings.append(args)

    monkeypatch.setattr(settings_module, "QMessageBox", _FakeMessageBox)
    try:
        dialog.save_and_apply()
        assert warnings and "disk full" in warnings[0][2]
        assert dialog.result() != int(QDialog.DialogCode.Accepted)
    finally:
        config.last_save_error = None
