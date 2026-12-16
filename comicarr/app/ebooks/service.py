#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Ebook library records and recoverable, copy-only imports."""

import hashlib
import json
import os
import stat
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from sqlalchemy import delete, select, update

from comicarr.app.common.library_roots import configured_library_roots
from comicarr.app.core import db, runtime
from comicarr.app.core.tables import ebook_editions, ebook_jobs, ebook_settings, ebooks
from comicarr.app.ebooks import epub, metadata, publication

_GUARD = Lock()
_ACTIVE_BOOKS = set()


class BookBusy(ValueError):
    pass


@contextmanager
def book_operation(book_id):
    """Claim one book without holding a mutex during I/O."""
    with _GUARD:
        if book_id in _ACTIVE_BOOKS:
            raise BookBusy("This ebook is already being updated. Try again shortly.")
        _ACTIVE_BOOKS.add(book_id)
    try:
        yield
    finally:
        with _GUARD:
            _ACTIVE_BOOKS.remove(book_id)


class ImportUnavailable(OSError):
    pass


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
        return {
            key: bool(row[key]) if isinstance(value, bool) else row[key] if row[key] is not None else value
            for key, value in DEFAULTS.items()
        }
    return DEFAULTS.copy()


def _overlap(first, second):
    return first.is_relative_to(second) or second.is_relative_to(first)


def configure(values):
    values = {**DEFAULTS, **values}
    for key in ("root", "download_root"):
        if values[key]:
            path = Path(values[key])
            if not path.is_absolute() or not path.is_dir() or path.resolve() == Path(path.anchor):
                raise ValueError("Choose an existing, absolute directory other than the filesystem root.")
            values[key] = str(path.resolve())
    root, downloads = values["root"], values["download_root"]
    other_roots = [Path(other).resolve() for other in configured_library_roots(runtime.current().config)]
    if any(_overlap(Path(directory), other) for directory in (root, downloads) if directory for other in other_roots):
        raise ValueError("Choose ebook directories separate from the comic and manga libraries.")
    if root and downloads and _overlap(Path(root), Path(downloads)):
        raise ValueError("Choose separate library and completed-download directories.")
    if values["automatic"] and not (root and downloads):
        raise ValueError("Automatic acquisition requires both directories.")
    with _GUARD:
        previous = settings()
        if any(values[key] != previous[key] for key in ("root", "download_root")) and _ACTIVE_BOOKS:
            raise BookBusy("Wait for active ebook operations before changing directories.")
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


def _library_query(offset, limit, query="", wanted=False, imported=False):
    stmt = select(ebooks).order_by(ebooks.c.title, ebooks.c.id).offset(offset).limit(limit)
    if query:
        needle = query.strip().lower()
        stmt = stmt.where(
            ebooks.c.title.icontains(needle, autoescape=True)
            | ebooks.c.authors.icontains(needle, autoescape=True)
            | ebooks.c.identifiers.icontains(needle, autoescape=True)
            | select(ebook_editions.c.id)
            .where(
                ebook_editions.c.book_id == ebooks.c.id,
                ebook_editions.c.isbn.icontains(needle, autoescape=True),
            )
            .exists()
        )
    if wanted:
        stmt = stmt.where(ebooks.c.wanted == 1)
    if imported:
        stmt = stmt.where(ebooks.c.imported_at.is_not(None))
    return stmt


def library_page(offset, limit, *, query="", wanted=False, available=False):
    records = _library_query(offset, limit + 1, query, wanted, available).subquery()
    edition_columns = [column.label("edition_" + column.name) for column in ebook_editions.c]
    rows = db.select_all(
        select(
            records,
            *edition_columns,
            ebook_jobs.c.title.label("release_title"),
            ebook_jobs.c.protocol,
            ebook_jobs.c.next_check_at,
        )
        .outerjoin(ebook_editions, ebook_editions.c.book_id == records.c.id)
        .outerjoin(ebook_jobs, ebook_jobs.c.book_id == records.c.id)
        .order_by(records.c.title, records.c.id)
    )
    root = _library_root(settings())
    items = []
    for row in rows[:limit]:
        book = _expand({column.name: row[column.name] for column in ebooks.c})
        installed = _library_file(book, root) is not None
        if available and not installed:
            continue
        items.append(
            {
                **book,
                "available": installed,
                "edition": {column.name: row["edition_" + column.name] for column in ebook_editions.c}
                if row["edition_id"]
                else None,
                "download": _download_info(row["release_title"], row["protocol"], row["next_check_at"]),
            }
        )
    return {"items": items, "next_offset": offset + limit if len(rows) > limit else None}


def catalog_page(offset, limit, query=""):
    rows = db.select_all(_library_query(offset, limit + 1, query, imported=True))
    root = _library_root(settings())
    return (
        [_expand(row) for row in rows[:limit] if _library_file(row, root)],
        len(rows) > limit,
    )


def existing_requests(book_ids):
    if not book_ids:
        return set()
    return {row["id"] for row in db.select_all(select(ebooks.c.id).where(ebooks.c.id.in_(book_ids)))}


def edition(book_id):
    return db.select_one(select(ebook_editions).where(ebook_editions.c.book_id == book_id))


def job(book_id):
    return db.select_one(select(ebook_jobs).where(ebook_jobs.c.book_id == book_id))


def _download_info(title, protocol, next_check_at):
    if title is None:
        return None
    return {"title": title, "protocol": protocol, "needs_review": next_check_at is None}


def detail(book):
    active = job(book["id"])
    return {
        **book,
        "available": library_file(book) is not None,
        "edition": edition(book["id"]),
        "download": _download_info(active["title"], active["protocol"], active["next_check_at"]) if active else None,
    }


def add(book_id, edition_id, monitored, wanted):
    with book_operation(book_id):
        if get_book(book_id):
            raise ValueError("The book is already in your library.")
        title, authors, preferred = metadata.lookup(book_id, edition_id)
        with db.get_engine().begin() as conn:
            conn.execute(
                ebooks.insert().values(
                    id=book_id,
                    title=title,
                    authors=json.dumps(authors, ensure_ascii=False),
                    monitored=int(monitored),
                    wanted=int(wanted),
                    identity_key=identity_key(title, authors),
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
    if not metadata.BOOK_ID.fullmatch(book["id"]):
        raise ValueError("Invalid book identifier.")
    return root / filename


def _library_root(config):
    if not config["root"]:
        return None
    root = Path(config["root"])
    try:
        if root.resolve(strict=True) == root and root.is_dir():
            return root
    except OSError:
        pass
    return None


def _library_file(book, root):
    if not book["imported_at"] or root is None or not metadata.BOOK_ID.fullmatch(book["id"]):
        return None
    path = root / (book["id"] + ".epub")
    try:
        if stat.S_ISREG(path.lstat().st_mode):
            return path
    except OSError:
        pass
    return None


def library_file(book):
    if not book["imported_at"]:
        return None
    return _library_file(book, _library_root(settings()))


def attachment_name(book):
    title = "".join(c for c in book["title"] if c.isprintable() and c not in '/\\:"').strip()
    return (title[:150] or book["id"]) + ".epub"


def import_stream(book, source):
    """Import an uploaded file under this book's operation claim."""
    with book_operation(book["id"]):
        _import_stream(book, source, edition(book["id"]))
    return detail(get_book(book["id"]))


def identity_key(title, authors):
    names = sorted({" ".join(sorted(metadata.words(author))) for author in authors if metadata.words(author)})
    if names:
        identity = json.dumps([metadata.words(title), names], ensure_ascii=False)
        return hashlib.sha256(identity.encode()).hexdigest()
    return None


def file_owner(digest):
    row = db.select_one(select(ebooks).where(ebooks.c.file_sha256 == digest))
    return _expand(row) if row else None


@contextmanager
def stage(source):
    library = _library_root(settings())
    if library is None:
        raise ValueError("The ebook library directory is unavailable.")
    with tempfile.NamedTemporaryFile(dir=library, prefix=".ebook-", suffix=".part", delete=False) as target:
        path = Path(target.name)
        digest = hashlib.sha256()
        try:
            size = 0
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > epub.MAX_BYTES:
                    raise ValueError("EPUB exceeds the size limit.")
                target.write(chunk)
                digest.update(chunk)
            target.flush()
            os.fsync(target.fileno())
            target.close()
            yield path, digest.hexdigest()
        finally:
            target.close()
            path.unlink(missing_ok=True)


def _import_stream(book, source, preferred):
    with stage(source) as (staging, digest):
        info = epub.verify_identity(staging, book, preferred)
        install(book, info, staging, digest)


def install(book, info, staging, digest, *, create=False, preferred=None):
    """Update the catalog only if we can publish or recognize the exact staged file."""
    destination = _destination(book, settings())
    if staging.parent != destination.parent:
        raise ValueError("The ebook library directory changed during import.")
    with book_operation("sha256:" + digest):
        owner = file_owner(digest)
        if owner and owner["id"] != book["id"]:
            raise ValueError("This exact EPUB is already assigned to another book.")
        if destination.exists() or destination.is_symlink():
            _check_existing(staging, destination)
        values = {
            "file_sha256": digest,
            "imported_at": now(),
            "wanted": 0,
            "message": None,
            "identifiers": json.dumps(info.identifiers, ensure_ascii=False),
            "description": book.get("description") or info.description or None,
            "language": book.get("language") or info.language or None,
            "identity_key": identity_key(book["title"], book["authors"]),
        }
        with db.get_engine().begin() as conn:
            if create:
                conn.execute(
                    ebooks.insert().values(
                        id=book["id"],
                        title=book["title"],
                        authors=json.dumps(book["authors"], ensure_ascii=False),
                        monitored=0,
                        **values,
                    )
                )
            else:
                conn.execute(update(ebooks).where(ebooks.c.id == book["id"]).values(**values))
            if (
                preferred
                and conn.execute(select(ebook_editions.c.id).where(ebook_editions.c.book_id == book["id"])).first()
                is None
            ):
                conn.execute(ebook_editions.insert().values(book_id=book["id"], **preferred))
            try:
                publication.publish(staging, destination)
            except FileExistsError:
                _check_existing(staging, destination)
            conn.execute(delete(ebook_jobs).where(ebook_jobs.c.book_id == book["id"]))


def _check_existing(staging, destination):
    if destination.is_symlink() or not destination.is_file():
        raise ValueError("The library destination is unsafe.")
    if not _same_bytes(staging, destination):
        raise ValueError("A different EPUB already occupies this book’s library path.")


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
        raise ImportUnavailable("The completed download is unavailable at the client path.")
    preferred = edition(book["id"])
    if location.is_file():
        if location.suffix.lower() != ".epub":
            raise ValueError("The completed file is not an EPUB.")
        with location.open("rb") as source:
            _import_stream(book, source, preferred)
        return
    candidates = location.rglob("*")
    matched = []
    inspected = 0
    for count, path in enumerate(candidates):
        if count >= 2000:
            raise ValueError("The download contains too many entries.")
        if path.suffix.lower() != ".epub" or path.resolve() != path or not path.is_file():
            continue
        inspected += 1
        if inspected > 16:
            raise ValueError("The download contains too many EPUB candidates. Import the correct file manually.")
        try:
            epub.verify_identity(path, book, preferred, full=False)
        except ValueError:
            continue
        matched.append(path)
        if len(matched) > 1:
            break
    if len(matched) != 1:
        raise ValueError("Expected exactly one validated, matching EPUB in the completed download.")
    with matched[0].open("rb") as source:
        _import_stream(book, source, preferred)
