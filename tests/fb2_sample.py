"""Сборка минимальных, но валидных по структуре FB2 в памяти для тестов."""

from __future__ import annotations

import base64
import zipfile
from io import BytesIO

FB2_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
  <description>
    <title-info>
      <genre>prose</genre>
      <author>
        <first-name>{first}</first-name>
        <last-name>{last}</last-name>
      </author>
      <book-title>{title}</book-title>
      {coverpage}
    </title-info>
    <document-info>
      <program-used>test</program-used>
    </document-info>
  </description>
  <body>
    <section id="s1">
      <title><p>Глава 1</p></title>
      <epigraph><p>Эпиграф главы.</p></epigraph>
      <p>Химик сказал сигнал громко.</p>
      <section>
        <title><p>Подраздел</p></title>
        <p>Вложенный текст подраздела.</p>
      </section>
    </section>
    <section id="s2">
      <title><p>Глава вторая</p></title>
      <p>Сигнала не было в тишине.</p>
    </section>
  </body>
  {binary}
</FictionBook>
"""


def make_fb2_bytes(
    *,
    title: str = "Тестовая книга ФБ2",
    first: str = "Иван",
    last: str = "Петров",
    cover_jpeg: bytes | None = None,
) -> bytes:
    """FB2 с двумя главами (в первой — эпиграф и вложенная секция)."""
    coverpage = '<coverpage><image l:href="#cov"/></coverpage>' if cover_jpeg else ""
    binary = ""
    if cover_jpeg:
        encoded = base64.b64encode(cover_jpeg).decode("ascii")
        binary = f'<binary id="cov" content-type="image/jpeg">{encoded}</binary>'
    xml = FB2_TEMPLATE.format(
        title=title, first=first, last=last, coverpage=coverpage, binary=binary
    )
    return xml.encode("utf-8")


def make_fb2_zip_bytes(**kwargs) -> bytes:
    """Тот же FB2, упакованный в ZIP как .fb2.zip."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("book.fb2", make_fb2_bytes(**kwargs))
    return buffer.getvalue()
