#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Bounded EPUB inspection without extracting any archive member."""

import re
import zlib
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from zipfile import ZIP_STORED, BadZipFile, ZipFile

from comicarr.app.common.series_names import identity_words as words
from comicarr.app.ebooks.metadata import author_forms, book_title_forms, isbn13

MIME = "application/epub+zip"
MAX_BYTES = 100 * 1024 * 1024
MAX_EXPANDED_BYTES = 512 * 1024 * 1024
MAX_XML = 2 * 1024 * 1024
CONTAINER = "{urn:oasis:names:tc:opendocument:xmlns:container}"
OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"


def _xml(archive, name):
    if archive.getinfo(name).file_size > MAX_XML:
        raise ValueError("EPUB XML exceeds the size limit.")
    raw = archive.read(name)
    contents = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", contents, re.I):
        raise ValueError("EPUB XML contains a prohibited declaration.")
    return ElementTree.fromstring(contents)


def _safe_name(name):
    return bool(
        name
        and not name.startswith("/")
        and "\\" not in name
        and all(part not in ("", ".", "..") for part in name.rstrip("/").split("/"))
    )


@dataclass(frozen=True)
class BookMetadata:
    title: str
    authors: list[str]
    isbns: set[str]
    identifiers: list[str]
    description: str
    language: str
    publisher: str
    published: str
    cover: str | None


def _text(node, field, limit):
    child = node.find(DC + field)
    return "".join(child.itertext()).strip()[:limit] if child is not None else ""


def _package_member(package_path, href):
    url = urlsplit(href)
    member = unquote(url.path)
    if url.scheme or url.netloc or not _safe_name(member):
        return None
    return str(PurePosixPath(package_path).parent / member)


def inspect(path, *, full=True):
    if hasattr(path, "seek"):
        path.seek(0, 2)
        size = path.tell()
        path.seek(0)
    else:
        size = path.stat().st_size
    if size > MAX_BYTES:
        raise ValueError("EPUB exceeds the size limit.")
    try:
        with ZipFile(path) as archive:
            members = archive.infolist()
            if (
                not members
                or len(members) > 5000
                or sum(m.file_size for m in members) > MAX_EXPANDED_BYTES
                or len(set(archive.namelist())) != len(members)
                or any(not _safe_name(m.filename) or m.flag_bits & 1 or (m.external_attr >> 28) == 10 for m in members)
            ):
                raise ValueError("EPUB contains unsafe archive entries.")
            first = members[0]
            if (
                first.filename != "mimetype"
                or first.compress_type != ZIP_STORED
                or first.file_size != len(MIME)
                or archive.read(first) != MIME.encode()
            ):
                raise ValueError("EPUB mimetype is missing or invalid.")
            if "META-INF/encryption.xml" in archive.namelist():
                raise ValueError("Encrypted or obfuscated EPUB resources are unsupported.")
            root = _xml(archive, "META-INF/container.xml").find(f"{CONTAINER}rootfiles/{CONTAINER}rootfile")
            if root is None or root.get("media-type") != "application/oebps-package+xml":
                raise ValueError("EPUB package metadata is missing.")
            package_path = root.get("full-path", "")
            if not _safe_name(package_path):
                raise ValueError("EPUB package path is invalid.")
            package = _xml(archive, package_path)
            manifest = {item.get("id"): item for item in package.findall(f"{OPF}manifest/{OPF}item")}
            spine = package.findall(f"{OPF}spine/{OPF}itemref")
            if package.tag != OPF + "package" or not spine:
                raise ValueError("EPUB has no reading order.")
            for ref in spine:
                item = manifest.get(ref.get("idref"))
                if item is None or item.get("media-type") != "application/xhtml+xml":
                    raise ValueError("EPUB reading order contains an invalid document.")
                href = urlsplit(item.get("href", ""))
                member = unquote(href.path)
                if href.scheme or href.netloc or not _safe_name(member):
                    raise ValueError("EPUB reading order contains an unsafe path.")
                name = str(PurePosixPath(package_path).parent / member)
                if archive.getinfo(name).is_dir():
                    raise ValueError("EPUB reading order points to a directory.")
            if full and archive.testzip() is not None:
                raise ValueError("EPUB archive failed its integrity check.")
            meta = package.find(OPF + "metadata")
            if meta is None:
                raise ValueError("EPUB metadata is missing.")
            title = _text(meta, "title", 500)
            authors = [(node.text or "").strip()[:250] for node in meta.findall(DC + "creator")[:32]]
            identifiers = list(
                dict.fromkeys(
                    (node.text or "").strip()[:250]
                    for node in meta.findall(DC + "identifier")[:32]
                    if (node.text or "").strip()
                )
            )
            isbns = {
                isbn
                for value in identifiers
                if (isbn := isbn13(re.sub(r"^(urn:)?isbn:", "", value, flags=re.I).strip()))
            }
            if not words(title):
                raise ValueError("EPUB title is missing.")
            cover_id = next(
                (node.get("content") for node in meta.findall(OPF + "meta") if node.get("name") == "cover"), None
            )
            cover_item = next(
                (node for node in manifest.values() if "cover-image" in node.get("properties", "").split()),
                manifest.get(cover_id),
            )
            cover = None
            if cover_item is not None:
                try:
                    candidate = _package_member(package_path, cover_item.get("href", ""))
                    if candidate in archive.namelist():
                        cover = candidate
                except ValueError:
                    pass  # A malformed optional cover does not invalidate a readable book.
            return BookMetadata(
                title,
                [author for author in authors if author],
                isbns,
                identifiers,
                _text(meta, "description", 10000),
                _text(meta, "language", 64),
                _text(meta, "publisher", 500),
                _text(meta, "date", 100),
                cover,
            )
    except (
        BadZipFile,
        ElementTree.ParseError,
        EOFError,
        KeyError,
        UnicodeError,
        NotImplementedError,
        RuntimeError,
        zlib.error,
    ) as e:
        raise ValueError("File is not a readable EPUB.") from e


def verify_identity(path, book, edition, *, full=True):
    info = inspect(path, full=full)
    match_identity(info, book, edition)
    return info


def match_identity(info, book, edition):
    expected = edition["isbn"] if edition else None
    if expected and info.isbns and expected not in info.isbns:
        raise ValueError("EPUB ISBN differs from the selected edition.")

    if tuple(words(info.title)) in book_title_forms(book, edition):
        actual = set().union(*(author_forms(author) for author in info.authors))
        requested = set().union(*(author_forms(author) for author in book["authors"]))
        if expected in info.isbns or actual.intersection(requested):
            return
    raise ValueError("EPUB title and author do not match the requested book.")
