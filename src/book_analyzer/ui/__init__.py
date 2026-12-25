# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""PySide6-интерфейс BookAnalyzer (фаза 2 миграции).

Окна: главное (загрузка и базовая статистика), читалка, «Лаборатория
текста» (аналитика) и настройки. Вся логика — в ``book_analyzer.core``;
виджеты только отображают результаты и испускают сигналы.
"""

from .main_window import MainWindow

__all__ = ["MainWindow"]
