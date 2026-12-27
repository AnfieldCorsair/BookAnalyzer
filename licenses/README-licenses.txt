Лицензии и уведомления о сторонних компонентах
================================================

BookAnalyzer распространяется как ZIP со сборкой PyInstaller (onedir).
В каталоге licenses/ рядом с исполняемым файлом лежат тексты лицензий
всех входящих компонентов; этот файл описывает, что это за файлы.

BookAnalyzer-LICENSE.txt
    Лицензия самого приложения — MIT + No Capture License (MITNC-1.1,
    ``LicenseRef-MITNC-1.1``). Текст ``LICENSE`` в корне репозитория:
    https://github.com/AnfieldCorsair/BookAnalyzer/blob/main/LICENSE

LGPL-3.0.txt, GPL-3.0.txt, GPL-2.0.txt
    Тексты GNU Lesser General Public License v3 и GNU General Public
    License v3/v2. Под этими лицензиями распространяется PySide6 (Qt),
    на котором построен интерфейс: пакет PySide6 Essentials публикуется
    под выражением ``LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only``;
    данная сборка распространяется по условиям LGPL-3.0 (текст LGPL
    включает GPL-3.0 по ссылке, поэтому приложены оба текста).
    Соответствующий исходный код PySide6 и Qt доступен по адресам:
    https://code.qt.io/cgit/pyside/pyside-setup.git
    https://www.qt.io/download-open-source

PySide6-METADATA.txt (если приложен)
    Метаданные установленного пакета PySide6 Essentials на момент
    сборки (версии, лицензионное выражение, авторы).

PySide6-SBOM.spdx.json (если приложен)
    SBOM (software bill of materials) пакета PySide6 в формате SPDX:
    перечень компонентов и их лицензий.

OFL-Literata.txt, OFL-PTSerif.txt
    Лицензия SIL Open Font License 1.1 встроенных шрифтов Literata
    и PT Serif.

PyInstaller-* (если приложены)
    Лицензии PyInstaller и его загрузчика (bootloader), которым
    собрана эта сборка: сам PyInstaller — под GPLv2 с исключением
    для загрузчика и собранных программ.
