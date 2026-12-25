# ruff: noqa: F821  # имена Analysis/PYZ/EXE/COLLECT/SPECPATH подставляет PyInstaller
"""Сборка BookAnalyzer в единый каталог (onedir) через PyInstaller.

Запуск:  pyinstaller packaging/book_analyzer.spec --noconfirm
Результат: dist/BookAnalyzer/BookAnalyzer(.exe)
Windows-.exe собирается на windows-latest в .github/workflows/build-exe.yml
(кросс-компиляция с Linux не поддерживается PyInstaller'ом).
"""

import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent  # SPECPATH — каталог packaging/, корень — уровнем выше
SRC = ROOT / "src"
FONTS_DIR = SRC / "book_analyzer" / "assets" / "fonts"
ICON_WINDOWS = ROOT / "packaging" / "icon.ico"
ICON_OTHER = ROOT / "packaging" / "icon.png"
VERSION_INFO = ROOT / "packaging" / "version_info.txt"

icon = str(ICON_WINDOWS if sys.platform.startswith("win") else ICON_OTHER)

a = Analysis(
    [str(SRC / "book_analyzer" / "__main__.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=[
        (str(ROOT / "LICENSE"), "."),
        # Встроенные шрифты читалки (Literata, PT Serif) + их OFL-тексты.
        (str(FONTS_DIR), "book_analyzer/assets/fonts"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BookAnalyzer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
    version=str(VERSION_INFO) if sys.platform.startswith("win") else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="BookAnalyzer",
)
