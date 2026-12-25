"""Согласование версий: пакет, pyproject и план линейки 1.0."""

import re
from pathlib import Path

import book_analyzer

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = "1.0.0a1"  # PEP 440: первая альфа для 1.0 (= 1.0.0-alpha.1)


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


def test_version_is_1_0_alpha():
    assert book_analyzer.__version__ == EXPECTED


def test_pyproject_version_matches_package():
    assert _pyproject_version() == book_analyzer.__version__


def test_license_ref_matches_root_license():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = "LicenseRef-MITNC-1.1"' in text
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert license_text.startswith("MIT + No Capture License (MITNC-1.1)")
    assert "SPDX-License-Identifier: LicenseRef-MITNC-1.1" in license_text
    assert "Copyright (c) 2026 AnfieldCorsair" in license_text
