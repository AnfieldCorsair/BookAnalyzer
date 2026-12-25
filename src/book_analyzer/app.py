"""Точка входа будущего PySide6-приложения.

Фаза 1 (core): графического интерфейса ещё нет, поэтому ``main`` честно
сообщает об этом и указывает на работающую legacy-версию. Фаза 2 заменит
тело на запуск ``ui.main_window``.
"""

from __future__ import annotations


def main() -> int:
    print(
        "BookAnalyzer: PySide6-интерфейс ещё в разработке (фаза 1 — ядро).\n"
        "Пока используйте legacy-версию: python legacy/book_analyzer.py"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
