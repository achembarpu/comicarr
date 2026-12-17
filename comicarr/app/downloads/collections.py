#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

"""Verify a completed comic collection against the tracked issue ledger."""

import hashlib
import json
import re
import shutil
import stat
from collections import defaultdict
from functools import lru_cache
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZipInfo

from rarfile import Error as RarError
from rarfile import RarFile
from sqlalchemy import func, select, update

from comicarr.app.attention import Failure, ManualReview, record
from comicarr.app.common.library_roots import is_strict_library_descendant
from comicarr.app.common.publication import publish
from comicarr.app.common.series_kind import is_magazine, is_manga
from comicarr.app.common.series_names import series_title_key
from comicarr.app.common.strings import filesafe
from comicarr.app.core import db, runtime
from comicarr.app.core.tables import comics, issues
from comicarr.app.downloads import journal
from comicarr.app.downloads.pp_commands import PostProcessCommandError, safe_walk, validate_mapped_path
from comicarr.app.manga.manga_parser import strip_trailing_tags
from comicarr.app.search.packs import collection_short_title, pack_search_enabled

MAX_ISSUES = 250
MAX_FILES = 30_000
MAX_PAGES = 2500
MAX_ARCHIVE_BYTES = 1024**3
_ARCHIVES = {".cbz", ".cbr", ".pdf"}
_IMAGES = {".jpg", ".jpeg", ".png", ".webp"}
_MEDIA_SUFFIXES = _ARCHIVES | _IMAGES
_NATURAL = re.compile(r"(\d+)")


class CollectionError(ValueError):
    """The release cannot be proven to be the requested collection."""


def enabled(config, provider_type="torznab"):
    if not getattr(config, "POST_PROCESSING", False):
        return False
    if provider_type == "newznab":
        return (
            str(getattr(config, "NZB_DOWNLOADER", "")) == "0"
            and bool(getattr(config, "SAB_CLIENT_POST_PROCESSING", False))
            and bool(getattr(config, "SAB_DIRECTORY", None))
        )
    return (
        provider_type == "torznab"
        and getattr(config, "ENABLE_TORRENTS", False)
        and str(getattr(config, "TORRENT_DOWNLOADER", "")) == "5"
        and bool(getattr(config, "QBITTORRENT_FOLDER", None))
        and runtime.current().os_detect != "Windows"
    )


def release_key(comic_id):
    return f"comic-collection:{comic_id}"


def candidate_id(provider_id, release_id):
    return hashlib.sha256(f"{provider_id}:{release_id}".encode()).hexdigest()


def tracked_collection(comic_id):
    """Return a known, contiguous numbered comic run and its version hash."""
    series = db.select_one(select(comics).where(comics.c.ComicID == comic_id))
    if not series or not pack_search_enabled(series.get("AllowPacks")) or is_manga(series) or is_magazine(series):
        return None
    rows = db.select_all(
        select(issues).where(issues.c.ComicID == comic_id).order_by(issues.c.Int_IssueNumber).limit(MAX_ISSUES + 1)
    )
    if not 2 <= len(rows) <= MAX_ISSUES or str(series.get("Total")) != str(len(rows)):
        return None
    if [row["Issue_Number"] for row in rows] != [str(number) for number in range(1, len(rows) + 1)]:
        return None
    manifest = [[row["IssueID"], row["Issue_Number"], row.get("IssueName") or ""] for row in rows]
    signature = hashlib.sha256(json.dumps([series["ComicName"], manifest], ensure_ascii=False).encode()).hexdigest()
    return series, rows, signature


def _album_matcher(rows, series_name):
    """Pre-index catalogue titles and keep numbering as corroborating evidence."""
    names = (series_name, collection_short_title(series_name))
    prefixes = sorted({tuple(series_title_key(name)) for name in names if name}, key=len, reverse=True)

    def normalize_key(key):
        return key[1:] if len(key) > 1 and key[0] == "the" else key

    def split_prefix(key):
        for prefix in prefixes:
            if key[: len(prefix)] == prefix and len(key) > len(prefix):
                return normalize_key(key[len(prefix) :]), True
        return key, False

    title_numbers = defaultdict(set)
    titles_by_number = {}
    for row in rows:
        number = int(row["Issue_Number"])
        key = tuple(series_title_key(row.get("IssueName") or ""))
        if key:
            aliases = {key, split_prefix(key)[0]}
            titles_by_number[number] = aliases
            for alias in aliases:
                title_numbers[alias].add(number)

    @lru_cache(maxsize=MAX_FILES)
    def match(label):
        key = tuple(series_title_key(strip_trailing_tags(label).strip()))
        key, prefixed = split_prefix(key)
        number = int(key[0]) if key and key[0].isdecimal() and len(key[0]) <= 4 else None
        if number is not None:
            key, nested_prefix = split_prefix(normalize_key(key[1:]))
            if not 1 <= number <= len(rows):
                return None
            if not key:
                return number if prefixed or nested_prefix else None
            titles = titles_by_number.get(number, ())
            if key in titles or (len(key) >= 3 and any(title[-len(key) :] == key for title in titles)):
                return number
            return None
        hits = title_numbers.get(key, ())
        return next(iter(hits)) if len(hits) == 1 else None

    return match


def _member_map(snapshot, rows, series_name, expected=None):
    root = validate_mapped_path(snapshot.get("folder"))
    paths = snapshot.get("complete_files") or []
    if len(snapshot.get("files") or []) > MAX_FILES:
        raise CollectionError("The downloader file list exceeds the collection limit.")
    match = _album_matcher(rows, series_name)

    archives = {}
    folders = {}
    for value in paths:
        if not isinstance(value, str) or "\x00" in value:
            raise CollectionError("The downloader returned an invalid file path.")
        path = Path(value)
        suffix = path.suffix.casefold()
        if suffix not in _MEDIA_SUFFIXES:
            continue
        if not path.is_absolute() or path.resolve() != path or not path.is_relative_to(root) or not path.is_file():
            raise CollectionError("A collection member is outside its download folder or missing.")
        if suffix in _ARCHIVES:
            number = match(path.stem)
            if number is not None:
                if number in archives:
                    raise CollectionError(f"Multiple archives claim album {number}.")
                archives[number] = path
            continue
        for parent in path.parents:
            if parent == root:
                break
            number = match(parent.name)
            if number is not None:
                existing = folders.setdefault(number, (parent, []))
                if existing[0] != parent:
                    raise CollectionError(f"Multiple page directories claim album {number}.")
                existing[1].append(path)
                break
    if set(archives).intersection(folders):
        raise CollectionError("An album appears as both an archive and loose pages.")
    expected = expected if expected is not None else set(range(1, len(rows) + 1))
    missing = sorted(expected - archives.keys() - folders.keys())
    if missing:
        detail = ", ".join(map(str, missing[:12]))
        raise CollectionError(f"Collection missing albums {detail} ({len(missing)} missing).")
    return archives, folders


def _image_magic(data):
    return data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or (
        len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    )


def _safe_member_path(filename):
    name = PurePosixPath(filename)
    return not name.is_absolute() and ".." not in name.parts and "\\" not in filename


def _validate_archive(path):
    if not 0 < path.stat().st_size <= MAX_ARCHIVE_BYTES:
        raise CollectionError("An album archive exceeds the file size limit.")
    suffix = path.suffix.casefold()
    if suffix == ".pdf":
        with path.open("rb") as stream:
            header = stream.read(8)
            stream.seek(max(0, path.stat().st_size - 8192))
            if not header.startswith(b"%PDF-") or not stream.read().rstrip().endswith(b"%%EOF"):
                raise CollectionError("The PDF album is incomplete or invalid.")
        return
    if suffix == ".cbr":
        try:
            with RarFile(path, errors="strict") as archive:
                members = archive.infolist()
                if len(members) > MAX_PAGES + 10 or sum(member.file_size for member in members) > MAX_ARCHIVE_BYTES:
                    raise CollectionError("An album archive exceeds the page or decoded size limit.")
                if archive.needs_password() or not any(
                    member.is_file() and PurePosixPath(member.filename).suffix.casefold() in _IMAGES
                    for member in members
                ):
                    raise CollectionError("The RAR album has no accessible image pages.")
                if any(member.is_symlink() or not _safe_member_path(member.filename) for member in members):
                    raise CollectionError("An album archive has an unsafe member.")
        except RarError as error:
            raise CollectionError("The RAR album directory could not be read.") from error
        return
    try:
        with ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > MAX_PAGES + 10 or sum(member.file_size for member in members) > MAX_ARCHIVE_BYTES:
                raise CollectionError("An album archive exceeds the page or decoded size limit.")
            found = False
            for member in members:
                name = PurePosixPath(member.filename)
                mode = member.external_attr >> 16
                if not _safe_member_path(member.filename) or stat.S_ISLNK(mode):
                    raise CollectionError("An album archive has an unsafe member.")
                if name.suffix.casefold() in _IMAGES:
                    with archive.open(member) as page:
                        if not _image_magic(page.read(12)):
                            raise CollectionError("An album archive contains an invalid image.")
                    found = True
            if not found or archive.testzip() is not None:
                raise CollectionError("An album has no readable pages or its archive is corrupt.")
    except (BadZipFile, RuntimeError, NotImplementedError) as error:
        raise CollectionError("An album archive could not be decoded.") from error


def _write_pages(paths, output):
    if not 1 <= len(paths) <= MAX_PAGES or sum(path.stat().st_size for path in paths) > MAX_ARCHIVE_BYTES:
        raise CollectionError("An album exceeds the page or decoded size limit.")

    def page_order(path):
        return ([int(part) if part.isdigit() else part.casefold() for part in _NATURAL.split(path.name)], path.name)

    if len({path.name.casefold() for path in paths}) != len(paths):
        raise CollectionError("An album has conflicting page names.")
    with ZipFile(output, "w") as archive:
        for index, path in enumerate(sorted(paths, key=page_order), 1):
            with path.open("rb") as source:
                if not _image_magic(source.read(12)):
                    raise CollectionError("An album contains an invalid image.")
                source.seek(0)
                with archive.open(ZipInfo(f"{index:04d}{path.suffix.casefold()}"), "w") as member:
                    shutil.copyfileobj(source, member)


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def import_collection(row, payload, snapshot):
    """Check all albums first, preserve the torrent, and commit all holdings together."""
    comic_id = payload["comicid"]
    tracked = tracked_collection(comic_id)
    if not tracked or tracked[2] != payload["collection_fingerprint"]:
        raise CollectionError("The tracked collection changed since it was grabbed.")
    series, records, _signature = tracked
    archives, folders = _member_map(snapshot, records, series["ComicName"])
    _install_members(row, payload, series, records, archives, folders)


def import_sab_download(row, payload, source):
    """Import a job-correlated issue or run from the configured SAB staging directory."""
    tracked = tracked_collection(payload["comicid"])
    if not tracked:
        raise CollectionError("The tracked run has no complete numbered issue ledger.")
    series, records, signature = tracked
    fingerprint = payload.get("collection_fingerprint")
    if fingerprint and fingerprint != signature:
        raise CollectionError("The tracked collection changed since it was grabbed.")

    root = validate_mapped_path(source, roots=[runtime.current().config.SAB_DIRECTORY])
    staging = Path(runtime.current().config.SAB_DIRECTORY).resolve()
    if not root.is_dir() or root == staging:
        raise CollectionError("SABnzbd did not report a separate completed-job folder.")
    paths = []
    for directory, _, filenames in safe_walk(root):
        if len(paths) + len(filenames) > MAX_FILES:
            raise CollectionError("The downloader file list exceeds the collection limit.")
        paths.extend(str(Path(directory) / filename) for filename in filenames)
    snapshot = {"folder": str(root), "complete_files": paths, "files": paths}
    if not fingerprint:
        selected = [record for record in records if str(record["IssueID"]) == str(row["issueid"])]
        if len(selected) != 1 or sum(Path(path).suffix.casefold() in _ARCHIVES for path in paths) != 1:
            raise CollectionError("The completed job does not contain one identifiable issue.")
        expected = {int(selected[0]["Issue_Number"])}
        archives, folders = _member_map(snapshot, records, series["ComicName"], expected)
        _install_members(row, payload, series, selected, archives, folders)
        return
    archives, folders = _member_map(snapshot, records, series["ComicName"])
    _install_members(row, payload, series, records, archives, folders)


def _install_members(row, payload, series, records, archives, folders):
    comic_id = series["ComicID"]
    root = Path(series.get("ComicLocation") or "")
    if root.resolve() != root or not is_strict_library_descendant(root, runtime.current().config):
        raise CollectionError("The collection destination is outside the configured library.")
    root.mkdir(parents=True, exist_ok=True)
    placements = []
    with TemporaryDirectory(prefix=".comicarr-collection-", dir=root) as work:
        for row_issue in records:
            number = int(row_issue["Issue_Number"])
            source = archives.get(number)
            suffix = source.suffix.casefold() if source else ".cbz"
            name = filesafe(row_issue.get("IssueName") or series["ComicName"]).strip()[:130]
            existing = row_issue.get("Location")
            owned = root / existing if existing and Path(existing).name == existing else None
            if (
                owned
                and not owned.is_symlink()
                and owned.is_file()
                and row_issue["Status"] in ("Downloaded", "Archived")
            ):
                if source:
                    _validate_archive(source)
                else:
                    _write_pages(folders[number][1], Path(work) / "verify.cbz")
                placements.append((row_issue, owned, None))
                continue
            target = root / f"{number:03d} - {name}{suffix}"
            staging = Path(work) / target.name
            if source:
                _validate_archive(source)
                shutil.copyfile(source, staging)
            else:
                _write_pages(folders[number][1], staging)
            if target.is_symlink() or (
                target.exists() and (not target.is_file() or _digest(target) != _digest(staging))
            ):
                raise CollectionError(f"Album {number} conflicts with an existing library file.")
            placements.append((row_issue, target, staging))
        for _row_issue, target, staging in placements:
            if staging is not None:
                try:
                    publish(staging, target)
                except FileExistsError as error:
                    if target.is_symlink() or not target.is_file() or _digest(target) != _digest(staging):
                        raise CollectionError("A library file changed during collection import.") from error
        with db.get_engine().begin() as conn:
            for row_issue, target, staging in placements:
                if staging is not None:
                    conn.execute(
                        update(issues)
                        .where(issues.c.IssueID == row_issue["IssueID"])
                        .values(Location=target.name, Status="Downloaded", ComicSize=str(target.stat().st_size))
                    )
            have = conn.execute(
                select(func.count())
                .select_from(issues)
                .where(issues.c.ComicID == comic_id, issues.c.Status.in_(("Downloaded", "Archived")))
            ).scalar_one()
            conn.execute(update(comics).where(comics.c.ComicID == comic_id).values(Have=have))
            if row.get("downloader_type") == "sabnzbd":
                from comicarr.app.downloads._postprocess_completion import delete_anchor

                delete_anchor(conn, row, payload)
            if not journal.mark_done(row["release_key"], payload=payload, conn=conn):
                raise CollectionError("The collection download is no longer active.")


def monitor(item):
    """Continue the one journal-owned torrent until its verified import is committed."""
    from comicarr.app.downloads.torrent import monitor as torrent_monitor

    row = journal.read_one(item["journal_release_key"])
    if not row or row.get("stage") != journal.SNATCHED:
        return None
    payload = journal.load_payload(row.get("payload_json"))
    fingerprint = payload.get("collection_fingerprint")
    digest = row.get("hash")
    if not fingerprint or not digest or row.get("downloader_type") != "qbittorrent":
        return None
    if str(item.get("hash") or "").casefold() != str(digest).casefold():
        return None
    snapshot = torrent_monitor.probe(digest)
    if not snapshot.get("reachable"):
        return 15
    if not snapshot.get("found"):
        _failure(row, payload, "The collection is no longer in qBittorrent.", missing=True)
        return None
    if not snapshot.get("completed"):
        return None if torrent_monitor.fail_over_stalled_qbittorrent(row, snapshot) else 5
    if not snapshot.get("files"):
        attempts = item["collection_manifest_attempts"] = item.get("collection_manifest_attempts", 0) + 1
        if attempts < 4:
            return 15
        _failure(row, payload, "qBittorrent reported completion without a file list.")
        return None
    lock = runtime.current().api_lock
    if not lock.acquire(blocking=False):
        return 5
    try:
        try:
            current = journal.read_one(row["release_key"])
            if not current or current.get("stage") != journal.SNATCHED or current.get("hash") != digest:
                return None
            import_collection(row, payload, snapshot)
        except (CollectionError, PostProcessCommandError) as error:
            _failure(row, payload, str(error))
        except OSError:
            item["collection_io_attempts"] = item.get("collection_io_attempts", 0) + 1
            if item["collection_io_attempts"] < 4:
                return 15
            record(
                ManualReview(
                    release_key=row["release_key"],
                    reason="collection_storage_unavailable",
                    payload=payload,
                    issue_id=row.get("issueid"),
                    provider=row.get("provider"),
                    comic_id=payload["comicid"],
                    download_hash=digest,
                )
            )
    finally:
        lock.release()
    return None


def _failure(row, payload, detail, *, missing=False):
    from comicarr.app.downloads.failed import retry_acquisition

    if getattr(runtime.current().config, "FAILED_AUTO", False) and retry_acquisition(row, "collection_download_failed"):
        return
    context = {
        "release_key": row["release_key"],
        "payload": dict(payload, fail_detail=detail),
        "issue_id": row.get("issueid"),
        "provider": row.get("provider"),
        "comic_id": payload["comicid"],
        "download_hash": row.get("hash"),
    }
    if missing:
        record(Failure(reason="collection_download_missing", **context))
    else:
        record(Failure(reason="collection_coverage_failed", **context))
