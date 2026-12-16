#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Ebook library records and recoverable, copy-only imports."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from sqlalchemy import delete, select, update

from comicarr.app.common.library_roots import configured_library_roots
from comicarr.app.core import db, runtime
from comicarr.app.core.tables import ebook_editions, ebook_jobs, ebook_settings, ebooks
from comicarr.app.ebooks import epub, metadata

LOCK = RLock()
DEFAULTS = {
    "root": "",
    "download_root": "",
    "categories": "7020",
    "torrent_first": True,
    "usenet": True,
    "automatic": False,
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def settings():
    row = db.select_one(select(ebook_settings).where(ebook_settings.c.id == 1))
    if row:
        return {key: bool(row[key]) if isinstance(value, bool) else row[key] for key, value in DEFAULTS.items()}
    return DEFAULTS.copy()


def _overlap(first, second):
    return first.is_relative_to(second) or second.is_relative_to(first)


def configure(values):
    with LOCK:
        previous = settings()
        for key in ("root", "download_root"):
            if values[key]:
                path = Path(values[key])
                if not path.is_absolute() or not path.is_dir() or path.resolve() == Path(path.anchor):
                    raise ValueError("Choose an existing, absolute directory other than the filesystem root.")
                values[key] = str(path.resolve())
        root, downloads = values["root"], values["download_root"]
        if root and any(
            _overlap(Path(root), Path(other).resolve()) for other in configured_library_roots(runtime.current().config)
        ):
            raise ValueError("Choose an ebook directory separate from the comic and manga libraries.")
        if root and downloads and _overlap(Path(root), Path(downloads)):
            raise ValueError("Choose separate library and completed-download directories.")
        if values["automatic"] and not (root and downloads):
            raise ValueError("Automatic acquisition requires both directories.")
        if root != previous["root"] and db.select_one(select(ebooks.c.id).where(ebooks.c.imported_at.is_not(None))):
            raise ValueError("The library directory is in use by imported books.")
        if (root, downloads) != (previous["root"], previous["download_root"]) and db.select_one(
            select(ebook_jobs.c.book_id).limit(1)
        ):
            raise ValueError("Finish or clear active acquisitions before changing directories.")
        db.upsert("ebook_settings", _database_values(values), {"id": 1})
    return settings()


def _database_values(values):
    return {key: int(value) if isinstance(value, bool) else value for key, value in values.items()}


def change(book_id, **values):
    with db.get_engine().begin() as conn:
        conn.execute(update(ebooks).where(ebooks.c.id == book_id).values(**_database_values(values)))


def get_book(book_id):
    row = db.select_one(select(ebooks).where(ebooks.c.id == book_id))
    return _expand(row) if row else None


def _expand(row):
    return {
        **row,
        "authors": json.loads(row["authors"]),
        "monitored": bool(row["monitored"]),
        "wanted": bool(row["wanted"]),
    }


def library():
    return [_expand(row) for row in db.select_all(select(ebooks).order_by(ebooks.c.title, ebooks.c.id))]


def edition(book_id):
    return db.select_one(select(ebook_editions).where(ebook_editions.c.book_id == book_id))


def job(book_id):
    return db.select_one(select(ebook_jobs).where(ebook_jobs.c.book_id == book_id))


def detail(book):
    active = job(book["id"])
    return {
        **book,
        "available": library_file(book) is not None,
        "edition": edition(book["id"]),
        "download": {"title": active["title"], "protocol": active["protocol"]} if active else None,
    }


def add(book_id, edition_id, monitored, wanted):
    with LOCK:
        if get_book(book_id):
            raise ValueError("The book is already in your library.")
        title, authors, preferred = metadata.lookup(book_id, edition_id)
        with db.get_engine().begin() as conn:
            conn.execute(
                ebooks.insert().values(
                    id=book_id,
                    title=title,
                    authors=json.dumps(authors),
                    monitored=int(monitored),
                    wanted=int(wanted),
                )
            )
            if preferred:
                conn.execute(ebook_editions.insert().values(book_id=book_id, **preferred))
    return detail(get_book(book_id))


def clear_job(book_id, message):
    with db.get_engine().begin() as conn:
        conn.execute(delete(ebook_jobs).where(ebook_jobs.c.book_id == book_id))
        conn.execute(update(ebooks).where(ebooks.c.id == book_id).values(message=message))


def _destination(book, config):
    root = Path(config["root"])
    if not config["root"] or not root.is_dir() or root.resolve() != root:
        raise ValueError("The ebook library directory is unavailable.")
    filename = book["id"] + ".epub"
    if not metadata.WORK_ID.fullmatch(book["id"]):
        raise ValueError("Invalid book identifier.")
    return root / filename


def library_file(book):
    if not book["imported_at"]:
        return None
    try:
        path = _destination(book, settings())
        if path.is_file() and not path.is_symlink() and path.resolve() == path:
            return path
    except (OSError, ValueError):
        return None
    return None


def attachment_name(book):
    title = "".join(c for c in book["title"] if c.isprintable() and c not in '/\\:"').strip()
    return (title[:150] or book["id"]) + ".epub"


def import_stream(book, source):
    """Validate a staged copy and install it without overwriting existing bytes."""
    with LOCK:
        config = settings()
        destination = _destination(book, config)
        preferred = edition(book["id"])
        # A deterministic staging name allows restart cleanup after a crash.
        staging = destination.with_suffix(".epub.part")
        staging.unlink(missing_ok=True)
        try:
            with staging.open("xb") as target:
                size = 0
                while chunk := source.read(1024 * 1024):
                    size += len(chunk)
                    if size > epub.MAX_BYTES:
                        raise ValueError("EPUB exceeds the size limit.")
                    target.write(chunk)
                target.flush()
                os.fsync(target.fileno())
            epub.verify_identity(staging, book, preferred)
            try:
                os.link(staging, destination, follow_symlinks=False)
            except FileExistsError:
                if destination.is_symlink() or not destination.is_file():
                    raise ValueError("The library destination is unsafe.") from None
                if not _same_bytes(staging, destination):
                    raise ValueError("A different EPUB already occupies this book’s library path.") from None
            with db.get_engine().begin() as conn:
                conn.execute(
                    update(ebooks)
                    .where(ebooks.c.id == book["id"])
                    .values(
                        imported_at=now(),
                        wanted=0,
                        message=None,
                    )
                )
                conn.execute(delete(ebook_jobs).where(ebook_jobs.c.book_id == book["id"]))
        finally:
            staging.unlink(missing_ok=True)
        return detail(get_book(book["id"]))


def _same_bytes(first, second):
    if first.stat().st_size != second.stat().st_size:
        return False
    with first.open("rb") as left, second.open("rb") as right:
        while chunk := left.read(1024 * 1024):
            if chunk != right.read(1024 * 1024):
                return False
    return True


def import_completed(book, reported_path):
    base = settings()["download_root"]
    if not base:
        raise ValueError("Configure the completed-download directory.")
    root = Path(base)
    location = Path(reported_path)
    if not location.is_absolute() or not location.is_relative_to(root) or location == root:
        raise ValueError("The client path is outside the configured download directory.")
    if location.resolve() != location or not location.exists():
        raise ValueError("The completed download is unavailable at the client path.")
    candidates = (location,) if location.is_file() else location.rglob("*")
    matched = []
    preferred = edition(book["id"])
    for count, path in enumerate(candidates):
        if count >= 2000:
            raise ValueError("The download contains too many entries.")
        if path.suffix.lower() != ".epub" or path.resolve() != path or not path.is_file():
            continue
        try:
            epub.verify_identity(path, book, preferred)
        except ValueError:
            continue
        matched.append(path)
    if len(matched) != 1:
        raise ValueError("Expected exactly one validated, matching EPUB in the completed download.")
    with matched[0].open("rb") as source:
        return import_stream(book, source)
