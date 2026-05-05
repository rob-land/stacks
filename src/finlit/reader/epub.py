"""Lightweight EPUB parser tailored for the Finlit reader.

Uses ebooklib if available, falling back to a manual zipfile-based parser
for systems where it isn't. Returns a flat list of "chapters" (each one a
chunk of HTML body content) plus a navigation/TOC tree.
"""
from __future__ import annotations

import logging
import os
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from typing import List, Optional
from urllib.parse import unquote
from xml.etree import ElementTree as ET

log = logging.getLogger(__name__)

NS = {
    "opf": "http://www.idpf.org/2007/opf",
    "dc": "http://purl.org/dc/elements/1.1/",
    "container": "urn:oasis:names:tc:opendocument:xmlns:container",
    "ncx": "http://www.daisy.org/z3986/2005/ncx/",
    "x": "http://www.w3.org/1999/xhtml",
}


@dataclass
class TocEntry:
    title: str
    href: str
    chapter_index: int = -1
    children: List["TocEntry"] = field(default_factory=list)


@dataclass
class Chapter:
    index: int
    href: str
    title: str
    html: str


@dataclass
class Book:
    title: str
    authors: List[str]
    language: str
    cover_html: Optional[str]
    chapters: List[Chapter]
    toc: List[TocEntry]
    resources: dict  # path -> bytes (images, css)


def open_book(path: str) -> Book:
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    if not zipfile.is_zipfile(path):
        raise ValueError(f"Not an EPUB: {path}")
    with zipfile.ZipFile(path) as zf:
        return _load(zf)


def _load(zf: zipfile.ZipFile) -> Book:
    container = zf.read("META-INF/container.xml")
    container_root = ET.fromstring(container)
    rootfile_el = container_root.find(".//container:rootfile", NS)
    if rootfile_el is None:
        raise ValueError("EPUB container has no rootfile")
    opf_path = rootfile_el.get("full-path")
    base = posixpath.dirname(opf_path)
    opf = ET.fromstring(zf.read(opf_path))

    metadata = opf.find("opf:metadata", NS)
    title = _findtext(metadata, "dc:title") or "Untitled"
    authors = [el.text or "" for el in metadata.findall("dc:creator", NS) if el.text]
    language = _findtext(metadata, "dc:language") or "en"

    manifest = {}
    for item in opf.findall("opf:manifest/opf:item", NS):
        manifest[item.get("id")] = {
            "href": item.get("href"),
            "media_type": item.get("media-type"),
            "properties": item.get("properties", ""),
        }

    spine_ids: List[str] = []
    for itemref in opf.findall("opf:spine/opf:itemref", NS):
        spine_ids.append(itemref.get("idref"))

    chapters: List[Chapter] = []
    resources: dict[str, bytes] = {}
    for ch_index, idref in enumerate(spine_ids):
        meta = manifest.get(idref)
        if not meta:
            continue
        href = meta["href"]
        full = posixpath.join(base, href) if base else href
        try:
            raw = zf.read(full).decode("utf-8", errors="replace")
        except KeyError:
            log.warning("Spine item %s missing", full)
            continue
        body = _extract_body(raw)
        body = _rewrite_resources(body, base, full, resources, zf)
        chapters.append(Chapter(index=ch_index, href=full, title="", html=body))

    toc = _load_toc(zf, opf, base, manifest, chapters)
    cover_html = chapters[0].html if chapters else None
    return Book(
        title=title.strip(),
        authors=[a.strip() for a in authors],
        language=language,
        cover_html=cover_html,
        chapters=chapters,
        toc=toc,
        resources=resources,
    )


def _findtext(parent, tag: str) -> Optional[str]:
    if parent is None:
        return None
    el = parent.find(tag, NS)
    if el is None or el.text is None:
        return None
    return el.text.strip()


_BODY_RE = re.compile(r"<body[^>]*>(.*?)</body>", re.IGNORECASE | re.DOTALL)


def _extract_body(html: str) -> str:
    match = _BODY_RE.search(html)
    if not match:
        return html
    return match.group(1)


_SRC_RE = re.compile(r'(src|href)="([^"]+)"', re.IGNORECASE)


def _rewrite_resources(html: str, base: str, current_file: str,
                       resources: dict, zf: zipfile.ZipFile) -> str:
    current_dir = posixpath.dirname(current_file)

    def repl(match: re.Match) -> str:
        attr = match.group(1)
        url = match.group(2)
        if url.startswith(("http://", "https://", "data:", "mailto:", "#")):
            return match.group(0)
        decoded = unquote(url.split("#", 1)[0])
        try:
            full = posixpath.normpath(posixpath.join(current_dir, decoded))
        except ValueError:
            return match.group(0)
        try:
            data = zf.read(full)
        except KeyError:
            return match.group(0)
        media = _guess_media_type(full)
        import base64
        encoded = base64.b64encode(data).decode("ascii")
        return f'{attr}="data:{media};base64,{encoded}"'

    return _SRC_RE.sub(repl, html)


_MEDIA_TYPES = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
    "gif": "image/gif", "webp": "image/webp", "svg": "image/svg+xml",
    "css": "text/css", "ttf": "font/ttf", "otf": "font/otf",
}


def _guess_media_type(path: str) -> str:
    ext = path.rsplit(".", 1)[-1].lower()
    return _MEDIA_TYPES.get(ext, "application/octet-stream")


def _load_toc(zf, opf, base: str, manifest: dict, chapters: List[Chapter]) -> List[TocEntry]:
    href_to_index = {}
    for ch in chapters:
        rel = posixpath.relpath(ch.href, base) if base else ch.href
        href_to_index[rel.lower()] = ch.index
        href_to_index[ch.href.lower()] = ch.index

    # EPUB 3 nav document
    nav_id = None
    for item_id, info in manifest.items():
        if "nav" in (info.get("properties") or ""):
            nav_id = item_id
            break
    if nav_id:
        try:
            nav_path = posixpath.join(base, manifest[nav_id]["href"])
            nav_html = zf.read(nav_path).decode("utf-8", errors="replace")
            return _parse_nav_html(nav_html, posixpath.dirname(nav_path), href_to_index)
        except Exception:
            log.exception("Failed to parse EPUB3 nav")

    # EPUB 2 NCX
    ncx_path = None
    spine_el = opf.find("opf:spine", NS)
    if spine_el is not None and spine_el.get("toc"):
        toc_id = spine_el.get("toc")
        if toc_id in manifest:
            ncx_path = posixpath.join(base, manifest[toc_id]["href"])
    if ncx_path:
        try:
            ncx_xml = ET.fromstring(zf.read(ncx_path))
            return _parse_ncx(ncx_xml, posixpath.dirname(ncx_path), href_to_index)
        except Exception:
            log.exception("Failed to parse NCX")

    # Fallback: just spine order with chapter numbers
    return [TocEntry(title=f"Chapter {i + 1}", href=ch.href, chapter_index=i)
            for i, ch in enumerate(chapters)]


def _parse_nav_html(html: str, base_dir: str, href_to_index: dict) -> List[TocEntry]:
    # Naive parse of <ol><li><a href="...">Title</a>...</li></ol>
    # to avoid pulling in a full HTML parser.
    entries: List[TocEntry] = []
    item_re = re.compile(r'<a[^>]+href="([^"#]+)(?:#[^"]*)?"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
    for m in item_re.finditer(html):
        href = m.group(1)
        title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        full = posixpath.normpath(posixpath.join(base_dir, href)) if base_dir else href
        idx = href_to_index.get(full.lower(), -1)
        if idx == -1:
            idx = href_to_index.get(href.lower(), -1)
        entries.append(TocEntry(title=title or "Section", href=full, chapter_index=idx))
    return entries


def _parse_ncx(xml, base_dir: str, href_to_index: dict) -> List[TocEntry]:
    entries: List[TocEntry] = []

    def visit(nav_point) -> TocEntry:
        title_el = nav_point.find("ncx:navLabel/ncx:text", NS)
        title = (title_el.text if title_el is not None and title_el.text else "Section").strip()
        content = nav_point.find("ncx:content", NS)
        href = content.get("src") if content is not None else ""
        href_clean = href.split("#", 1)[0]
        full = posixpath.normpath(posixpath.join(base_dir, href_clean)) if base_dir else href_clean
        idx = href_to_index.get(full.lower(), -1)
        node = TocEntry(title=title, href=full, chapter_index=idx)
        for child in nav_point.findall("ncx:navPoint", NS):
            node.children.append(visit(child))
        return node

    for nav in xml.findall("ncx:navMap/ncx:navPoint", NS):
        entries.append(visit(nav))
    return entries
