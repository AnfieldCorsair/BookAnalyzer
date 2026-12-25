# SPDX-License-Identifier: LicenseRef-MITNC-1.1
# Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE
"""Хранилище заметок: версионированный JSON рядом с конфигом (рядом с ``config.json``).

Формат файла (``annotations.json``): ``{"version": 1, "annotations": [...]}``,
каждая запись — словарь ``core.annotations.Annotation``. Битый файл не роняет
приложение: начинается с пустого списка (та же философия, что у ConfigManager).
Платформенную часть (путь) задаёт ``ConfigManager.annotations_path``, домен —
``core.annotations``: на Android-порту тот же JSON читается локальным стором.
"""

from __future__ import annotations

import json
from pathlib import Path

from book_analyzer.core.annotations import Annotation, sort_annotations

STORE_VERSION = 1


class AnnotationStore:
    """JSON-стор аннотаций одной книги/всех книг; путь задаётся вызывающим."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._annotations: list[Annotation] = []
        self.load()

    def load(self) -> None:
        self._annotations = []
        if not self.path.exists():
            return
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:  # noqa: BLE001 -- как в ConfigManager: не роняем приложение
            return
        if not isinstance(data, dict):
            return
        raw = data.get("annotations")
        if not isinstance(raw, list):
            return
        for entry in raw:
            if isinstance(entry, dict) and entry.get("quote"):
                self._annotations.append(Annotation.from_dict(entry))

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": STORE_VERSION,
                "annotations": [a.to_dict() for a in self._annotations],
            }
            with self.path.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
        except Exception:  # noqa: BLE001, S110 -- ошибка записи не должна ронять читалку
            pass

    def all(self) -> list[Annotation]:
        return list(self._annotations)

    def list_for_book(self, book_path: str | None) -> list[Annotation]:
        if not book_path:
            return []
        return sort_annotations(
            [a for a in self._annotations if a.book_path == book_path]
        )

    def get(self, annotation_id: str) -> Annotation | None:
        for annotation in self._annotations:
            if annotation.id == annotation_id:
                return annotation
        return None

    def add(self, annotation: Annotation) -> Annotation:
        self._annotations.append(annotation)
        self.save()
        return annotation

    def update(self, annotation: Annotation) -> bool:
        for index, existing in enumerate(self._annotations):
            if existing.id == annotation.id:
                self._annotations[index] = annotation
                self.save()
                return True
        return False

    def remove(self, annotation_id: str) -> bool:
        before = len(self._annotations)
        self._annotations = [
            a for a in self._annotations if a.id != annotation_id
        ]
        if len(self._annotations) != before:
            self.save()
            return True
        return False
