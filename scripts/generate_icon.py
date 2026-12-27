#!/usr/bin/env python3
"""Сгенерировать иконку BookAnalyzer (packaging/icon.png и packaging/icon.ico).

Дизайн рисуется QPainter'ом: скруглённый квадрат в цвете темы Dark,
открытая книга и янтарная закладка. Для .ico нужен Pillow (только для
генерации; в рантайм-зависимости приложения он не входит):

    pip install pillow
    python scripts/generate_icon.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QPainter,
    QPainterPath,
)
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "packaging"
SIZE = 512


def draw_icon(size: int = SIZE) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Фон: скруглённый квадрат (палитра Dark, select_bg).
    background = QPainterPath()
    margin = size * 0.04
    background.addRoundedRect(
        margin, margin, size - 2 * margin, size - 2 * margin, size * 0.18, size * 0.18
    )
    painter.fillPath(background, QColor("#2a5d8f"))

    # Открытая книга: две страницы белым с лёгкой обводкой.
    page = QPainterPath()
    cx, cy = size * 0.50, size * 0.34
    half_w, height = size * 0.30, size * 0.38
    page.moveTo(cx, cy)
    page.cubicTo(
        cx - half_w * 0.55,
        cy - size * 0.07,
        cx - half_w,
        cy + size * 0.02,
        cx - half_w,
        cy + height,
    )
    page.lineTo(cx, cy + height - size * 0.06)
    page.lineTo(cx + half_w, cy + height)
    page.cubicTo(cx + half_w, cy + size * 0.02, cx + half_w * 0.55, cy - size * 0.07, cx, cy)
    page.closeSubpath()
    painter.fillPath(page, QColor("#fdf6e3"))

    # Корешок и строки текста.
    painter.setPen(QColor("#8b7666"))
    painter.drawLine(int(cx), int(cy + size * 0.03), int(cx), int(cy + height - size * 0.06))
    painter.setPen(QColor("#c19e68"))
    for i, y_offset in enumerate((0.10, 0.19, 0.28)):
        y = int(cy + size * y_offset)
        painter.drawLine(int(cx - half_w * 0.78), y, int(cx - half_w * 0.18), y)
        painter.drawLine(int(cx + half_w * 0.18), y, int(cx + half_w * 0.78), y)

    # Закладка-лента (янтарная, как select в Sepia).
    bookmark = QPainterPath()
    bx, by = size * 0.63, size * 0.52
    bw, bh = size * 0.10, size * 0.30
    bookmark.moveTo(bx, by)
    bookmark.lineTo(bx + bw, by)
    bookmark.lineTo(bx + bw, by + bh)
    bookmark.lineTo(bx + bw / 2, by + bh - size * 0.07)
    bookmark.lineTo(bx, by + bh)
    bookmark.closeSubpath()
    painter.fillPath(bookmark, QColor("#e8a33d"))

    painter.end()
    return image


def main() -> int:
    app = QApplication(sys.argv)  # noqa: F841 - нужна платформа для QImage
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    image = draw_icon()

    png_path = OUT_DIR / "icon.png"
    if not image.save(str(png_path), "PNG"):
        print("failed to save icon.png", file=sys.stderr)
        return 1
    print(f"saved {png_path}")

    try:
        from PIL import Image
    except ImportError:
        print("Pillow not installed: icon.ico skipped (pip install pillow)")
        return 0

    ico_path = OUT_DIR / "icon.ico"
    pil_image = Image.open(png_path).convert("RGBA")
    pil_image.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"saved {ico_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
