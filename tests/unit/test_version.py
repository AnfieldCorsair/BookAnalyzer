"""Согласование версий: пакет, pyproject и план линейки 1.0."""

import re
from pathlib import Path

import book_analyzer

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = "1.0.0b2"  # PEP 440: вторая бета для 1.0 (= 1.0.0-beta.2)


def _pyproject_version() -> str:
    try:
        import tomllib

        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        return str(data["project"]["version"])
    except ModuleNotFoundError:  # Python 3.10: tomllib нет в stdlib
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
        assert match is not None
        return match.group(1)


def test_version_is_expected_release():
    assert book_analyzer.__version__ == EXPECTED


def test_pyproject_version_matches_package():
    assert _pyproject_version() == book_analyzer.__version__


def _expected_quadruple(version: str) -> tuple[int, int, int, int]:
    """PEP 440 → Windows-четвёрка: aN → N, bN → 10 + N (беты после альф)."""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:([ab])(\d+))?", version)
    assert match is not None, version
    major, minor, patch, stage, stage_num = match.groups()
    if stage == "b":
        fourth = 10 + int(stage_num)
    elif stage == "a":
        fourth = int(stage_num)
    else:
        fourth = 0
    return int(major), int(minor), int(patch), fourth


def test_version_info_matches_package_and_pyproject():
    """version_info.txt — четвёртое место версии (после релизной гонки a2,
    где ProductVersion отставал на альфу): сверяем все три формы."""
    text = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")
    quad_match = re.search(r"filevers=\(([^)]*)\)", text)
    assert quad_match is not None
    filevers = tuple(int(part) for part in quad_match.group(1).split(","))
    file_version = re.search(r"StringStruct\('FileVersion', '([^']+)'\)", text)
    product_version = re.search(r"StringStruct\('ProductVersion', '([^']+)'\)", text)
    assert file_version is not None and product_version is not None

    quad = _expected_quadruple(EXPECTED)
    assert _pyproject_version() == EXPECTED
    assert filevers == quad
    assert file_version.group(1) == ".".join(str(part) for part in quad)
    assert product_version.group(1) == EXPECTED


def test_readme_header_mentions_release_version():
    """Заголовок README показывает релизную версию — пятое место сверки.

    Заголовок окна главного окна проверяется в UI-тестах
    (tests/ui/test_app.py): там Qt доступен, здесь — только файлы.
    """
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"# 📖 Book Analyzer {EXPECTED}" in readme
    assert f"тег `v{EXPECTED}`" in readme


def test_license_ref_matches_root_license():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = "LicenseRef-MITNC-1.1"' in text
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert license_text.startswith("MIT + No Capture License (MITNC-1.1)")
    assert "SPDX-License-Identifier: LicenseRef-MITNC-1.1" in license_text
    assert "Copyright (c) 2026 AnfieldCorsair" in license_text


def test_screenshot_script_guards_title_and_tag_versions():
    # #17: скрипт скриншотов обязан падать, когда версия в заголовке окна
    # или ближайший git-тег расходятся с версией в коде, а не снимать
    # кадры с чужой версией.
    script = (ROOT / "scripts" / "make_screenshots.py").read_text(encoding="utf-8")
    assert "windowTitle()" in script
    assert "_tag_mismatch" in script
    assert "__version__" in script
