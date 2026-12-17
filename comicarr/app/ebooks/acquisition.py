#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Prowlarr ebook search and durable qBittorrent/SABnzbd reconciliation."""

import hashlib
import re
import tempfile
from base64 import b32decode
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs, urljoin, urlsplit
from uuid import uuid4

import requests
from sqlalchemy import select, update

from comicarr.app.common.series_names import identity_words
from comicarr.app.common.torrent_hash import info_hash
from comicarr.app.core import db, logger, runtime
from comicarr.app.core.tables import ebook_jobs, ebooks
from comicarr.app.downloads.sabnzbd import SABnzbd
from comicarr.app.downloads.torrent.clients.qbittorrent import TorrentClient
from comicarr.app.ebooks import descriptor, metadata, service
from comicarr.app.search import prowlarr

CATEGORY = "comicarr-ebooks"
MAX_DESCRIPTOR = 5 * 1024 * 1024
MAX_SEARCH_RESPONSE = 2 * 1024 * 1024
AUTOMATIC_QUALIFIERS = {"epub", "ebook", "ebooks", "retail", "english", "en", "drm", "free"}
WRONG_FORMATS = {"audiobook", "audiobooks", "omnibus", "collection", "boxset", "cbz", "cbr", "m4b", "mp3"}
ISBN_PATTERN = re.compile(r"(?<!\d)97[89](?:[- ]?\d){10}(?!\d)|(?<!\d)\d{9}[0-9X](?!\w)", re.I)


class ProviderError(Exception):
    pass


def _read_bounded(response, limit):
    body = bytearray()
    for chunk in response.iter_content(64 * 1024):
        body.extend(chunk)
        if len(body) > limit:
            raise ProviderError("Prowlarr response exceeds the size limit.")
    return bytes(body)


def _remove_sequence(tokens, sequence):
    width = len(sequence)
    for index in range(len(tokens) - width + 1):
        if width and tokens[index : index + width] == sequence:
            return tokens[:index] + tokens[index + width :]
    return None


def _matches(title, book, edition):
    """Return None for unrelated releases or whether a plausible release can auto-grab."""
    tokens = tuple(identity_words(title))
    expected = edition["isbn"] if edition else None
    explicit = {isbn for match in ISBN_PATTERN.findall(title) if (isbn := metadata.isbn13(match))}
    # An explicitly different edition cannot be reselected manually from this list.
    if expected and explicit and expected not in explicit:
        return None

    plausible = False
    for term in metadata.book_title_forms(book, edition):
        after_title = _remove_sequence(tokens, term)
        if after_title is None:
            continue
        for author in book["authors"]:
            for form in metadata.author_forms(author):
                remainder = _remove_sequence(after_title, form)
                if remainder is None or WRONG_FORMATS.intersection(remainder):
                    continue
                plausible = True
                if (
                    "epub" in remainder
                    and len(explicit) <= 1
                    and all(
                        token in AUTOMATIC_QUALIFIERS or re.fullmatch(r"(?:19|20)[0-9]{2}", token)
                        for token in remainder
                    )
                ):
                    return True

    # ISBN-only reporting is common on Usenet. Unknown mixed formats remain review-only.
    if expected in explicit and not WRONG_FORMATS.intersection(tokens):
        return "epub" in tokens and explicit == {expected}
    return False if plausible else None


def _known_hash(entry):
    digest = str(entry.get("infoHash") or "").lower()
    if re.fullmatch(r"[a-f0-9]{40}", digest) and digest != "0" * 40:
        return digest
    for value in (entry.get("magnetUrl"), entry.link):
        if isinstance(value, str) and value.startswith("magnet:"):
            try:
                digest = _torrent_hash(value)
                if digest != "0" * 40:
                    return digest
            except ProviderError:
                continue
    return None


def releases(book):
    config = runtime.current().config
    prefs = service.settings()
    if not prowlarr.configured(config):
        raise ProviderError("Enable Prowlarr and save its URL and API key in Settings.")
    protocols = [
        protocol for protocol in (prowlarr.TORRENT, prowlarr.USENET) if protocol == prowlarr.TORRENT or prefs["usenet"]
    ]
    preferred = service.edition(book["id"])
    query = " ".join((book["title"], *book["authors"][:1]))
    queries = [query]
    if preferred and preferred["isbn"]:
        queries.append(preferred["isbn"])
    endpoint = prowlarr.base_url(config.PROWLARR_HOST) + prowlarr.SEARCH_PATH
    found = {}
    for value in queries:
        try:
            by_protocol = _search_indexers(endpoint, value, config, prefs, protocols)
        except ProviderError:
            if found:
                break  # Keep useful title matches when the supplementary ISBN search fails.
            raise
        for protocol, entries in by_protocol.items():
            for entry in entries[:100]:
                eligible = _matches(entry.title, book, preferred)
                if eligible is None:
                    continue
                link = entry.link
                try:
                    source = urlsplit(link)
                except ValueError:
                    continue
                server = urlsplit(endpoint)
                same_origin = (source.scheme, source.netloc) == (server.scheme, server.netloc)
                if not (
                    same_origin
                    or (protocol == prowlarr.TORRENT and source.scheme == "magnet")
                    or descriptor.provider_target(link, prefs["descriptor_hosts"])
                ):
                    continue
                identity = entry.id if entry.id != entry.link else f"{entry.title}\n{entry.size}"
                digest = _known_hash(entry) if protocol == prowlarr.TORRENT else None
                unique = digest or f"{entry.indexer}\n{identity}"
                key = hashlib.sha256(f"{protocol}\n{unique}".encode()).hexdigest()
                candidate = {
                    "id": key,
                    "title": entry.title,
                    "protocol": protocol,
                    "link": link,
                    "indexer": entry.indexer,
                    "seeders": _number(entry.get("seeders")),
                    "size": _number(entry.size),
                    "eligible": eligible,
                }
                existing = found.get(key)
                if not existing or (eligible, candidate["seeders"]) > (existing["eligible"], existing["seeders"]):
                    found[key] = candidate

    first = prowlarr.TORRENT if prefs["torrent_first"] else prowlarr.USENET
    return sorted(
        found.values(),
        key=lambda item: (item["protocol"] != first, not item["eligible"], -item["seeders"], item["title"]),
    )


def _search_indexers(endpoint, query, config, prefs, protocols):
    try:
        with requests.get(
            endpoint,
            stream=True,
            timeout=10,
            allow_redirects=False,
            params={"type": "search", "limit": 100, "query": query, "categories": prefs["categories"].split(",")},
            headers={"X-Api-Key": config.PROWLARR_APIKEY},
            verify=config.PROWLARR_VERIFY,
        ) as response:
            if response.status_code != 200:
                raise ProviderError(f"Prowlarr returned HTTP {response.status_code}.")
            content = _read_bounded(response, MAX_SEARCH_RESPONSE)
    except requests.RequestException as e:
        raise ProviderError("Could not reach Prowlarr.") from e
    try:
        return {protocol: prowlarr.entries_from_response(content, protocol) for protocol in protocols}
    except ValueError as e:
        raise ProviderError("Prowlarr returned an unreadable search response.") from e


def _number(value):
    try:
        return max(0, int(value or 0))
    except (ValueError, TypeError):
        return 0


def _torrent_client():
    config = runtime.current().config
    client = TorrentClient()
    client.connect(config.QBITTORRENT_HOST, config.QBITTORRENT_USERNAME, config.QBITTORRENT_PASSWORD)
    if not client.authenticated:
        raise ProviderError("Could not connect to qBittorrent.")
    return client


def _descriptor(link, *, torrent):
    config = runtime.current().config
    hosts = service.settings()["descriptor_hosts"]
    queue_origin = urlsplit(prowlarr.base_url(config.PROWLARR_HOST))
    parsed = urlsplit(link)
    if (parsed.scheme, parsed.netloc) != (queue_origin.scheme, queue_origin.netloc):
        return _provider_descriptor(link, hosts, torrent)
    try:
        with requests.get(
            link,
            stream=True,
            verify=config.PROWLARR_VERIFY,
            allow_redirects=False,
            timeout=15,
        ) as response:
            location = response.headers.get("Location", "")
            if response.is_redirect and location:
                return _provider_descriptor(urljoin(link, location), hosts, torrent)
            if response.status_code != 200:
                raise ProviderError(f"Prowlarr download returned HTTP {response.status_code}.")
            return _magnet_or_bytes(_read_bounded(response, MAX_DESCRIPTOR), torrent)
    except requests.RequestException as e:
        raise ProviderError("Could not retrieve the Prowlarr download descriptor.") from e


def _provider_descriptor(url, hosts, torrent):
    if torrent and url.startswith("magnet:"):
        return url
    target = descriptor.provider_target(url, hosts)
    if target is None:
        raise ProviderError("The download redirects to a host outside the ebook descriptor allowlist.")
    try:
        return _magnet_or_bytes(descriptor.fetch(target, MAX_DESCRIPTOR), torrent)
    except descriptor.DescriptorError as e:
        raise ProviderError(str(e)) from e


def _magnet_or_bytes(data, torrent):
    if torrent and data.startswith(b"magnet:") and len(data) <= 8192:
        try:
            return data.decode("ascii").strip()
        except UnicodeError as e:
            raise ProviderError("The download returned an invalid magnet.") from e
    return data


def _torrent_hash(magnet):
    for value in parse_qs(urlsplit(magnet).query).get("xt", []):
        match = re.fullmatch(r"urn:btih:([0-9A-F]{40}|[A-Z2-7]{32})", value, re.I)
        if match:
            digest = match[1]
            return digest.lower() if len(digest) == 40 else b32decode(digest.upper()).hex()
    raise ProviderError("The torrent magnet has no supported info hash.")


def _write_client_id(book_id, client_id):
    with db.get_engine().begin() as conn:
        conn.execute(update(ebook_jobs).where(ebook_jobs.c.book_id == book_id).values(client_id=client_id))


def _submit(book, release):
    config = runtime.current().config
    torrent = release["protocol"] == prowlarr.TORRENT
    link = release["link"]
    is_magnet = torrent and link.startswith("magnet:")
    if torrent:
        client = _torrent_client()
    elif not (config.SAB_HOST and config.SAB_APIKEY):
        raise ProviderError("Configure SABnzbd in Settings.")
    payload = None if is_magnet else _descriptor(link, torrent=torrent)
    if isinstance(payload, str):
        link, is_magnet, payload = payload, True, None
    if torrent:
        try:
            client_id = _torrent_hash(link) if is_magnet else info_hash(payload).lower()
        except (ValueError, RecursionError) as e:
            raise ProviderError("The torrent descriptor is invalid.") from e
        try:
            existing = client.list_torrents(client_id)
        except Exception as e:
            raise ProviderError("Could not check qBittorrent for this release.") from e
        if existing:
            raise ProviderError("qBittorrent already has this release.")
    elif b"<nzb" not in payload[:65536].lower():
        raise ProviderError("The indexer did not return an NZB descriptor.")

    token = uuid4().hex
    with db.get_engine().begin() as conn:
        conn.execute(
            ebook_jobs.insert().values(
                book_id=book["id"],
                token=token,
                protocol=release["protocol"],
                client_id=client_id if torrent else None,
                next_check_at=service.now(),
                title=release["title"],
            )
        )
    service.change(book["id"], message=None)
    try:
        if torrent:
            params = {"urls": link} if is_magnet else {"torrent_files": payload}
            client.client.torrents_add(**params, category=CATEGORY, tags=token)
        else:
            name = "comicarr-ebook-" + token
            params = {
                "apikey": config.SAB_APIKEY,
                "mode": "addfile",
                "nzbname": name,
                "output": "json",
                "cat": CATEGORY,
                "script": "None",
            }
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / (name + ".nzb")
                path.write_bytes(payload)
                result = SABnzbd(params).sender(path)
            if result["status"]:
                _write_client_id(book["id"], result["nzo_id"])
            else:
                raise ProviderError("SABnzbd did not acknowledge the submission.")
    except Exception as e:
        service.change(book["id"], message="Download submission is awaiting confirmation from the client.")
        raise ProviderError("Download submission is awaiting confirmation from the client.") from e


def grab(book, release_id=None, *, scheduled=False):
    with service.book_operation(book["id"]):
        book = service.get_book(book["id"])
        if scheduled and not (book["wanted"] and book["monitored"] and service.settings()["automatic"]):
            return None
        if service.job(book["id"]) or service.library_file(book):
            raise ValueError("This book already has an active download or a library file.")
        prefs = service.settings()
        if not (prefs["root"] and prefs["download_root"]):
            raise ValueError("Configure the ebook library and download directories first.")
        service.change(book["id"], checked_at=service.now())
        deadline = monotonic() + 35
        candidates = [item for item in releases(book) if not release_id or item["id"] == release_id]
        if release_id and not candidates:
            raise ValueError("This release is no longer available. Search indexers again.")
        failures = []
        attempts = {prowlarr.TORRENT: 0, prowlarr.USENET: 0}
        for item in candidates:
            protocol = item["protocol"]
            if not release_id and (not item["eligible"] or protocol == prowlarr.TORRENT and item["seeders"] < 1):
                continue
            if attempts[protocol] >= 2:
                continue
            if monotonic() >= deadline:
                failures.append("The release search reached its time budget. Try again.")
                break
            attempts[protocol] += 1
            try:
                _submit(book, item)
            except ProviderError as e:
                if release_id or service.job(book["id"]):
                    raise
                failures.append(str(e))
                continue
            return service.detail(service.get_book(book["id"]))
        message = failures[-1] if failures else "No eligible EPUB release could be sent to a download client."
        service.change(book["id"], message=message)
        return service.detail(service.get_book(book["id"]))


def _completed(job):
    token = job["token"]
    if job["protocol"] == prowlarr.TORRENT:
        client = _torrent_client()
        rows = client.list_torrents(job["client_id"])
        for row in rows:
            if row.get("category") == CATEGORY and token in {tag.strip() for tag in row.get("tags", "").split(",")}:
                if row.get("state") in {"error", "missingFiles"}:
                    raise ValueError("qBittorrent reported a failed download.")
                if row.get("progress") == 1 and row.get("amount_left") == 0:
                    if not row.get("content_path"):
                        raise service.ImportUnavailable("qBittorrent did not return a completed path.")
                    return True, row["content_path"]
                return True, None
        return False, None

    client = SABnzbd({})
    name = "comicarr-ebook-" + token
    for row in client.list_history_slots(search=name, limit=20):
        if not _sab_matches(row, job, name):
            continue
        if row.get("status") == "Failed":
            raise ValueError("SABnzbd reported a failed download.")
        if row.get("status") == "Completed":
            if not row.get("storage"):
                raise service.ImportUnavailable("SABnzbd did not return a completed path.")
            return True, row["storage"]
        return True, None
    for row in client.list_queue_slots(
        search=None if job["client_id"] else name,
        limit=20,
        nzo_id=job["client_id"],
    ):
        if _sab_matches(row, job, name):
            if not job["client_id"] and row.get("nzo_id"):
                _write_client_id(job["book_id"], row["nzo_id"])
            return True, None
    return False, None


def _sab_matches(row, job, name):
    if row.get("category", row.get("cat")) != CATEGORY:
        return False
    if job["client_id"]:
        return row.get("nzo_id") == job["client_id"]
    return any(row.get(field) in (name, name + ".nzb") for field in ("name", "nzb_name", "filename"))


def _schedule(book_id, *, after=None, missing_since=None, message=None):
    if after is not None:
        after = (datetime.now(timezone.utc) + after).isoformat(timespec="seconds")
    with db.get_engine().begin() as conn:
        conn.execute(
            update(ebook_jobs)
            .where(ebook_jobs.c.book_id == book_id)
            .values(
                next_check_at=after,
                missing_since=missing_since,
            )
        )
        conn.execute(update(ebooks).where(ebooks.c.id == book_id).values(message=message))


def reconcile(book_id, *, force=False):
    with service.book_operation(book_id):
        active = service.job(book_id)
        book = service.get_book(book_id)
        if not active or not book:
            return
        current = service.now()
        if not force and (active["next_check_at"] is None or active["next_check_at"] > current):
            return
        try:
            present, path = _completed(active)
            if path:
                service.import_completed(book, path)
                return
            if present:
                _schedule(book_id, after=timedelta(minutes=3))
                return
            missing = active["missing_since"] or current
            elapsed = datetime.fromisoformat(current) - datetime.fromisoformat(missing)
            if elapsed >= timedelta(minutes=15):
                _schedule(
                    book_id,
                    missing_since=missing,
                    message=(
                        "The download client no longer lists this job. Check the client, then clear tracking or retry the check."
                    ),
                )
            else:
                _schedule(
                    book_id,
                    after=timedelta(minutes=3),
                    missing_since=missing,
                    message="Waiting for the download client to list this job.",
                )
        except service.ImportUnavailable as e:
            _schedule(book_id, after=timedelta(minutes=30), message=str(e))
        except Exception as e:
            if isinstance(e, ValueError) and not isinstance(e, requests.RequestException):
                _schedule(book_id, message=str(e))
            else:
                logger.warn(f"[EBOOKS] Could not reconcile {book_id}: {type(e).__name__}")
                _schedule(
                    book_id,
                    after=timedelta(minutes=30),
                    message="Could not check the download client or open its completed path.",
                )


def tick():
    if not service.settings()["root"]:
        return
    jobs = db.select_all(
        select(ebook_jobs.c.book_id)
        .where(ebook_jobs.c.next_check_at <= service.now())
        .order_by(ebook_jobs.c.next_check_at, ebook_jobs.c.book_id)
        .limit(4)
    )
    for job in jobs:
        try:
            reconcile(job["book_id"])
        except service.BookBusy:
            continue
    if not service.settings()["automatic"]:
        return
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat(timespec="seconds")
    backlog = db.select_all(
        select(ebooks.c.id)
        .where(
            ebooks.c.wanted == 1,
            ebooks.c.monitored == 1,
            ebooks.c.imported_at.is_(None),
            (ebooks.c.checked_at.is_(None) | (ebooks.c.checked_at < cutoff)),
            ~select(ebook_jobs.c.book_id).where(ebook_jobs.c.book_id == ebooks.c.id).exists(),
        )
        .order_by(ebooks.c.checked_at, ebooks.c.id)
        .limit(3)
    )
    for item in backlog:
        try:
            grab(service.get_book(item["id"]), scheduled=True)
        except service.BookBusy:
            continue
        except (ProviderError, ValueError) as e:
            service.change(item["id"], message=str(e))
        except Exception as e:
            logger.warn(f"[EBOOKS] Could not search {item['id']}: {type(e).__name__}")
            service.change(item["id"], message="Automatic ebook search failed. Check the client settings.")
