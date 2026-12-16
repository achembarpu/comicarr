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
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from zipfile import ZIP_STORED, BadZipFile, ZipFile

from comicarr.app.ebooks.metadata import isbn13, words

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
    contents = archive.read(name).decode("utf-8-sig")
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


def inspect(path, *, full=True):
    if path.stat().st_size > MAX_BYTES:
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
            title = meta.findtext(DC + "title", "").strip()
            authors = [(node.text or "").strip() for node in meta.findall(DC + "creator")]
            isbns = {
                isbn
                for node in meta.findall(DC + "identifier")
                if (isbn := isbn13(re.sub(r"^(urn:)?isbn:", "", node.text or "", flags=re.I).strip()))
            }
            if not words(title):
                raise ValueError("EPUB title is missing.")
            return title, authors, isbns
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
    title, authors, isbns = inspect(path, full=full)
    expected = edition["isbn"] if edition else None
    if expected and isbns:
        if expected in isbns:
            return
        raise ValueError("EPUB ISBN differs from the selected edition.")
    titles = {tuple(words(book["title"]))}
    if edition:
        titles.add(tuple(words(edition["title"])))
    if tuple(words(title)) in titles and any(
        sorted(words(author)) == sorted(words(candidate))
        for author in authors
        if words(author)
        for candidate in book["authors"]
    ):
        return
    raise ValueError("EPUB title and author do not match the requested book.")
