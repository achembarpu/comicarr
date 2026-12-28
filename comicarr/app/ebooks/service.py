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
import shutil
import stat
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4

from sqlalchemy import delete, func, select, update

from comicarr.app.common import publication
from comicarr.app.common.library_roots import configured_library_roots
from comicarr.app.common.series_names import identity_words
from comicarr.app.core import db, runtime
from comicarr.app.core.tables import ebook_covers, ebook_editions, ebook_jobs, ebook_settings, ebooks
from comicarr.app.ebooks import artwork, descriptor, epub, metadata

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
    "descriptor_hosts": "",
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
    values["descriptor_hosts"] = descriptor.normalize_hosts(values["descriptor_hosts"])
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
        "identifiers": json.loads(row["identifiers"]) if row.get("identifiers") else [],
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


def library_page(
    offset,
    limit,
    *,
    query="",
    wanted=False,
    available=False,
    monitored=None,
    downloading=False,
    sort="title",
    desc=False,
):
    stmt = _library_query(offset, limit + 1, query, wanted, available)
    if monitored is not None:
        stmt = stmt.where(ebooks.c.monitored == int(monitored))
    if downloading:
        stmt = stmt.where(select(ebook_jobs.c.book_id).where(ebook_jobs.c.book_id == ebooks.c.id).exists())

    def ordering(columns):
        key = func.lower(columns[sort])
        return (key.desc() if desc else key, columns.id)

    # Count before paging. Available pages can have gaps when files are missing.
    records = (
        stmt.order_by(None).order_by(*ordering(ebooks.c)).add_columns(func.count().over().label("total")).subquery()
    )
    edition_columns = [column.label("edition_" + column.name) for column in ebook_editions.c]
    rows = db.select_all(
        select(
            records,
            *edition_columns,
            ebook_jobs.c.title.label("release_title"),
            ebook_jobs.c.protocol,
            ebook_jobs.c.next_check_at,
            ebook_covers.c.book_id.label("cover_id"),
            ebook_covers.c.custom.label("custom_cover"),
        )
        .outerjoin(ebook_editions, ebook_editions.c.book_id == records.c.id)
        .outerjoin(ebook_jobs, ebook_jobs.c.book_id == records.c.id)
        .outerjoin(ebook_covers, ebook_covers.c.book_id == records.c.id)
        .order_by(*ordering(records.c))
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
                "has_cover": row["cover_id"] is not None,
                "has_custom_cover": bool(row["custom_cover"]),
                "edition": {column.name: row["edition_" + column.name] for column in ebook_editions.c}
                if row["edition_id"]
                else None,
                "download": _download_info(row["release_title"], row["protocol"], row["next_check_at"]),
            }
        )
    total = rows[0]["total"] if rows else 0
    if offset and not rows:
        total = db.select_one(
            select(func.count().label("total")).select_from(stmt.limit(None).offset(None).order_by(None).subquery())
        )["total"]
    return {"items": items, "total": total, "next_offset": offset + limit if len(rows) > limit else None}


def catalog_page(offset, limit, query=""):
    records = _library_query(offset, limit + 1, query, imported=True).subquery()
    rows = db.select_all(
        select(records, ebook_covers.c.book_id.label("cover_id"))
        .outerjoin(ebook_covers, ebook_covers.c.book_id == records.c.id)
        .order_by(records.c.title, records.c.id)
    )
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
    art = db.select_one(select(ebook_covers.c.custom).where(ebook_covers.c.book_id == book["id"]))
    return {
        **book,
        "available": library_file(book) is not None,
        "has_cover": art is not None,
        "has_custom_cover": bool(art and art["custom"]),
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
    names = sorted({" ".join(sorted(identity_words(author))) for author in authors if identity_words(author)})
    if names:
        identity = json.dumps([identity_words(title), names], ensure_ascii=False)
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
    embedded_cover = artwork.from_epub(staging, info.cover)
    with book_operation("sha256:" + digest):
        owner = file_owner(digest)
        if owner and owner["id"] != book["id"]:
            raise ValueError("This exact EPUB is already assigned to another book.")
        existing = None
        if destination.exists() or destination.is_symlink():
            existing = _check_existing(staging, destination)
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
            if (
                embedded_cover
                and conn.execute(select(ebook_covers.c.book_id).where(ebook_covers.c.book_id == book["id"])).first()
                is None
            ):
                conn.execute(ebook_covers.insert().values(book_id=book["id"], jpeg=embedded_cover, custom=0))
            if existing is not None:
                if existing != _file_stamp(destination):
                    raise ValueError("The installed EPUB changed during import. Try again.")
            else:
                try:
                    publication.publish(staging, destination)
                except FileExistsError:
                    _check_existing(staging, destination)
            conn.execute(delete(ebook_jobs).where(ebook_jobs.c.book_id == book["id"]))


def _file_stamp(path):
    entry = path.lstat()
    if not stat.S_ISREG(entry.st_mode):
        raise ValueError("The library destination is unsafe.")
    return entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns, entry.st_ctime_ns


def _check_existing(staging, destination):
    before = _file_stamp(destination)
    if not _same_bytes(staging, destination):
        raise ValueError("A different EPUB already occupies this book’s library path.")
    if before != _file_stamp(destination):
        raise ValueError("The installed EPUB changed during import. Try again.")
    return before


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


def add_local(title, authors, isbn=None):
    title = title.strip()
    authors = [author.strip() for author in authors if author.strip()]
    if not identity_words(title):
        raise ValueError("Enter a book title.")
    isbn = _normalized_isbn(isbn)
    key = identity_key(title, authors)
    with book_operation("local-title:" + (key or title.casefold())):
        if key and db.select_one(select(ebooks.c.id).where(ebooks.c.identity_key == key).limit(1)):
            raise ValueError("This title and author are already in your ebook library.")
        if isbn and db.select_one(select(ebook_editions.c.id).where(ebook_editions.c.isbn == isbn).limit(1)):
            raise ValueError("This ISBN is already in your ebook library.")
        book_id = "local-" + uuid4().hex[:26]
        with db.get_engine().begin() as conn:
            conn.execute(
                ebooks.insert().values(
                    id=book_id,
                    title=title,
                    authors=json.dumps(authors, ensure_ascii=False),
                    wanted=1,
                    monitored=1,
                    identity_key=key,
                )
            )
            if isbn:
                conn.execute(ebook_editions.insert().values(book_id=book_id, id=book_id, isbn=isbn, title=title))
    return detail(get_book(book_id))


def _normalized_isbn(isbn):
    if not isbn or not isbn.strip():
        return None
    normalized = metadata.isbn13(isbn)
    if normalized is None:
        raise ValueError("Enter a valid ISBN-10 or ISBN-13.")
    return normalized


def edit_metadata(book, changes):
    title = changes["title"].strip()
    if not identity_words(title):
        raise ValueError("Enter a book title.")
    authors = [author.strip() for author in changes["authors"] if author.strip()]
    isbn = _normalized_isbn(changes["isbn"])
    existing = edition(book["id"])
    edition_values = {
        "id": existing["id"] if existing else book["id"],
        "title": changes["edition_title"].strip() or title,
        "isbn": isbn,
        "publisher": changes["publisher"].strip() or None,
        "published": changes["published"].strip() or None,
    }
    with db.get_engine().begin() as conn:
        conn.execute(
            update(ebooks)
            .where(ebooks.c.id == book["id"])
            .values(
                title=title,
                authors=json.dumps(authors, ensure_ascii=False),
                identity_key=identity_key(title, authors),
                description=changes["description"].strip() or None,
                language=changes["language"].strip() or None,
                checked_at=None,
            )
        )
        if isbn or changes["edition_title"].strip() or edition_values["publisher"] or edition_values["published"]:
            if existing:
                conn.execute(
                    update(ebook_editions).where(ebook_editions.c.book_id == book["id"]).values(**edition_values)
                )
            else:
                conn.execute(ebook_editions.insert().values(book_id=book["id"], **edition_values))
        elif existing:
            conn.execute(delete(ebook_editions).where(ebook_editions.c.book_id == book["id"]))
    return detail(get_book(book["id"]))


def cover(book_id):
    return db.select_one(select(ebook_covers.c.jpeg).where(ebook_covers.c.book_id == book_id))


def set_cover(book, data=None):
    jpeg = artwork.jpeg(data) if data is not None else None
    if data is None and (path := library_file(book)):
        info = epub.inspect(path, full=False)
        jpeg = artwork.from_epub(path, info.cover)
    with db.get_engine().begin() as conn:
        conn.execute(delete(ebook_covers).where(ebook_covers.c.book_id == book["id"]))
        if jpeg:
            conn.execute(ebook_covers.insert().values(book_id=book["id"], jpeg=jpeg, custom=int(data is not None)))
    return detail(get_book(book["id"]))


def remove(book):
    """Remove a catalogue entry, retaining a recovery copy of a managed EPUB."""
    if job(book["id"]):
        raise ValueError("Clear the active download before removing this book.")
    archive = None
    if book["imported_at"]:
        root = _library_root(settings())
        if root is None:
            raise ValueError("The ebook library directory is unavailable.")
        source = root / (book["id"] + ".epub")
        if source.is_symlink() or source.exists() and not source.is_file():
            raise ValueError("The library destination is unsafe.")
        if source.is_file():
            archive_dir = root / ".removed"
            archive_dir.mkdir(exist_ok=True)
            if archive_dir.resolve() != archive_dir or not archive_dir.is_dir():
                raise ValueError("The removed-books folder is unsafe.")
            with (
                source.open("rb") as stream,
                tempfile.NamedTemporaryFile(dir=archive_dir, prefix=".ebook-", suffix=".part", delete=False) as staged,
            ):
                path = Path(staged.name)
                try:
                    shutil.copyfileobj(stream, staged)
                    staged.flush()
                    os.fsync(staged.fileno())
                    staged.close()
                    with path.open("rb") as copy:
                        digest = hashlib.file_digest(copy, "sha256").hexdigest()
                    archive = archive_dir / f"{book['id']}-{digest}.epub"
                    try:
                        publication.publish(path, archive)
                    except FileExistsError:
                        _check_existing(path, archive)
                    if not _same_bytes(source, archive):
                        raise ValueError("The EPUB changed while it was being archived. Try again.")
                    source.unlink()
                finally:
                    staged.close()
                    path.unlink(missing_ok=True)
    with db.get_engine().begin() as conn:
        conn.execute(delete(ebook_covers).where(ebook_covers.c.book_id == book["id"]))
        conn.execute(delete(ebook_editions).where(ebook_editions.c.book_id == book["id"]))
        conn.execute(delete(ebooks).where(ebooks.c.id == book["id"]))
    return {"removed": True, "archive": str(archive.relative_to(root)) if archive else None}
