"""Hardening (бета): тексты лицензий Qt/PySide6 едут в ZIP релизной сборки.

Контракт: канонические тексты LGPL-3.0/GPL-3.0/GPL-2.0 лежат в ``licenses/``
репозитория, а workflow ``build-exe`` перед архивацией укладывает их (вместе
с лицензией приложения и OFL шрифтов) каталогом ``licenses/`` в сборку —
иначе LGPL-дистрибутив PySide6 в закрытом виде не соответствовал бы условиям.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LICENSES = ROOT / "licenses"
WORKFLOW = ROOT / ".github" / "workflows" / "build-exe.yml"


def test_vendored_license_texts_present():
    lgpl = (LICENSES / "LGPL-3.0.txt").read_text(encoding="utf-8")
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in lgpl
    assert "Version 3, 29 June 2007" in lgpl
    gpl3 = (LICENSES / "GPL-3.0.txt").read_text(encoding="utf-8")
    assert "GNU GENERAL PUBLIC LICENSE" in gpl3
    assert "Version 3, 29 June 2007" in gpl3
    gpl2 = (LICENSES / "GPL-2.0.txt").read_text(encoding="utf-8")
    assert "GNU GENERAL PUBLIC LICENSE" in gpl2
    assert "Version 2, June 1991" in gpl2


def test_license_index_describes_components():
    index = (LICENSES / "README-licenses.txt").read_text(encoding="utf-8")
    assert "PySide6" in index
    assert "LGPL-3.0" in index
    assert "OFL" in index


def test_workflow_stages_license_texts_into_zip():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    assert "Stage license texts" in workflow
    assert "dist/BookAnalyzer/licenses" in workflow
    for name in ("LGPL-3.0.txt", "GPL-3.0.txt", "GPL-2.0.txt", "README-licenses.txt"):
        assert name in workflow
    assert "BookAnalyzer-LICENSE.txt" in workflow
    # Шаг обязан идти до архивации, иначе каталог в ZIP не попадёт.
    assert workflow.index("Stage license texts") < workflow.index("Archive and checksum")
