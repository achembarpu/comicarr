#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

"""Review and adopt EPUB uploads into the managed ebook library."""

import hashlib
import json
from uuid import uuid4

from sqlalchemy import func, or_, select

from comicarr.app.core import db
from comicarr.app.core.tables import ebook_editions, ebooks
from comicarr.app.ebooks import epub, service


def _matches(title, authors, isbns):
    key = service.identity_key(title, authors)
    criteria = [func.lower(ebooks.c.title) == title.lower()]
    if key:
        criteria.append(ebooks.c.identity_key == key)
    if isbns:
        criteria.append(ebook_editions.c.isbn.in_(isbns))
    rows = db.select_all(
        select(ebooks.c.id, ebooks.c.title, ebooks.c.authors, ebooks.c.imported_at, ebook_editions.c.isbn)
        .outerjoin(ebook_editions, ebook_editions.c.book_id == ebooks.c.id)
        .where(or_(*criteria))
        .order_by(ebooks.c.title, ebooks.c.id)
        .limit(25)
    )
    return [{**row, "authors": json.loads(row["authors"])} for row in rows]


def _suggest(info):
    matches = _matches(info.title, info.authors, info.isbns)
    certain = []
    for row in matches:
        try:
            epub.match_identity(info, row, row if row["isbn"] else None)
        except ValueError:
            continue
        certain.append(row)
    target = certain[0]["id"] if len(certain) == 1 and len(matches) == 1 else None
    return matches, target


def preview(source):
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(1024 * 1024):
        size += len(chunk)
        if size > epub.MAX_BYTES:
            raise ValueError("EPUB exceeds the size limit.")
        digest.update(chunk)
    digest = digest.hexdigest()
    info = epub.inspect(source, full=False)
    owner = service.file_owner(digest)
    matches, target = _suggest(info)
    return {
        "sha256": digest,
        "title": info.title,
        "authors": info.authors,
        "isbns": sorted(info.isbns),
        "language": info.language,
        "publisher": info.publisher,
        "matches": [
            {
                "id": row["id"],
                "title": row["title"],
                "authors": row["authors"],
                "isbn": row["isbn"],
                "available": service.library_file(row) is not None,
            }
            for row in matches
        ],
        "suggested_id": target,
        "exact_id": owner["id"] if owner and service.library_file(owner) else None,
    }


def adopt(source, expected_digest, *, target_id=None, separate=False):
    with service.book_operation(f"file-import:{uuid4().hex}"), service.stage(source) as (path, digest):
        if digest != expected_digest:
            raise ValueError("These bytes differ from the preview. Preview the file again.")
        owner = service.file_owner(digest)
        if owner and service.library_file(owner):
            return {"duplicate": True, "book": service.detail(owner)}
        info = epub.inspect(path)
        matches, suggested = _suggest(info)
        local_id = "local-" + digest[:26]
        if owner and target_id and target_id != owner["id"]:
            raise ValueError("Restore this file to its existing book first.")
        target = target_id or (owner["id"] if owner else None if separate else suggested)
        if matches and not target and not separate:
            raise ValueError("Review the existing matches or confirm that this is a separate book.")
        book_id = target or local_id
        with service.book_operation(book_id):
            book = service.get_book(book_id)
            if target and not book:
                raise ValueError("The selected book is no longer in the library.")
            if book:
                if service.job(book_id):
                    raise ValueError("Clear the active download before attaching this EPUB.")
                epub.match_identity(info, book, service.edition(book_id))
            else:
                book = {"id": book_id, "title": info.title, "authors": info.authors}
            selected_isbn = next(iter(info.isbns)) if len(info.isbns) == 1 else None
            preferred = {
                "id": book_id,
                "title": info.title,
                "isbn": selected_isbn,
                "publisher": info.publisher or None,
                "published": info.published or None,
            }
            service.install(book, info, path, digest, create=service.get_book(book_id) is None, preferred=preferred)
            return {"duplicate": False, "book": service.detail(service.get_book(book_id))}
