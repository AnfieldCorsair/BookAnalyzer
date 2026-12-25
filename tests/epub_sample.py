"""Сборка минимальных, но валидных по структуре EPUB в памяти для тестов."""

from __future__ import annotations

import zipfile
from io import BytesIO

CONTAINER_XML = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OPF/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""

XHTML_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
  <head><title>{head_title}</title></head>
  <body>{body}</body>
</html>
"""


def xhtml(body: str, head_title: str = "") -> str:
    return XHTML_TEMPLATE.format(head_title=head_title, body=body)


def make_epub_bytes(
    documents: dict[str, str],
    spine_order: list[str] | None = None,
    *,
    title: str = "Тестовая книга",
    author: str = "Автор Тестов",
    linear_no: set[str] | None = None,
    extra_files: dict[str, bytes] | None = None,
    cover: tuple[str, bytes, str] | None = None,
) -> bytes:
    """EPUB из документов ``{путь внутри OPF/: xhtml}``; spine — по умолчанию все.

    ``cover=(href внутри OPF/, байты, media-type)`` добавляет в манифест
    item обложки (``properties="cover-image"``) и сам файл в архив.
    """
    linear_no = linear_no or set()
    spine_order = spine_order or list(documents)
    items = []
    refs = []
    for index, path in enumerate(documents, start=1):
        items.append(
            f'    <item id="doc{index}" href="{path}" '
            f'media-type="application/xhtml+xml"/>'
        )
    if cover is not None:
        cover_href, _cover_bytes, cover_media = cover
        items.append(
            f'    <item id="cover-image" href="{cover_href}" '
            f'media-type="{cover_media}" properties="cover-image"/>'
        )
    for path in spine_order:
        index = list(documents).index(path) + 1
        linear = ' linear="no"' if path in linear_no else ""
        refs.append(f'    <itemref idref="doc{index}"{linear}/>')
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="bookid">test-book</dc:identifier>
    <dc:title>{title}</dc:title>
    <dc:creator>{author}</dc:creator>
    <dc:language>ru</dc:language>
  </metadata>
  <manifest>
{chr(10).join(items)}
  </manifest>
  <spine>
{chr(10).join(refs)}
  </spine>
</package>
"""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        # По спецификации EPUB mimetype кладётся первым и без сжатия.
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        archive.writestr(info, "application/epub+zip")
        archive.writestr("META-INF/container.xml", CONTAINER_XML)
        archive.writestr("OPF/content.opf", opf)
        for path, content in documents.items():
            archive.writestr(f"OPF/{path}", content)
        if cover is not None:
            cover_href, cover_bytes, _cover_media = cover
            archive.writestr(f"OPF/{cover_href}", cover_bytes)
        for path, content in (extra_files or {}).items():
            archive.writestr(path, content)
    return buffer.getvalue()
