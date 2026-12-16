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
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import requests
from sqlalchemy import select, update

from comicarr.app.common.torrent_hash import info_hash
from comicarr.app.core import db, logger, runtime
from comicarr.app.core.tables import ebook_jobs, ebooks
from comicarr.app.downloads.sabnzbd import SABnzbd
from comicarr.app.downloads.torrent.clients.qbittorrent import TorrentClient
from comicarr.app.ebooks import metadata, service
from comicarr.app.search import prowlarr

CATEGORY = "comicarr-ebooks"
MAX_DESCRIPTOR = 5 * 1024 * 1024


class ProviderError(Exception):
    pass


def _http(get, url, **kwargs):
    try:
        response = get(url, timeout=15, allow_redirects=False, **kwargs)
        if response.status_code != 200:
            raise ProviderError(f"Prowlarr returned HTTP {response.status_code}.")
        return response
    except requests.RequestException as e:
        raise ProviderError("Could not reach Prowlarr.") from e


def _matches(title, book, edition):
    words = metadata.words(title)
    if {"audiobook", "audiobooks", "omnibus", "collection", "boxset", "cbz", "cbr", "m4b", "mp3"} & set(words):
        return False
    if "epub" not in words:
        return False
    expected = edition["isbn"] if edition else None
    if expected and any(
        metadata.isbn13(match) == expected
        for match in re.findall(r"(?<!\d)97[89](?:[- ]?\d){10}(?!\d)|(?<!\d)\d{9}[0-9X](?!\w)", title, re.I)
    ):
        return True
    targets = [book["title"]] + ([edition["title"]] if edition else [])
    return any(metadata.contains(words, metadata.words(target)) for target in targets) and any(
        metadata.contains(words, name) or metadata.contains(words, name[-1:] + name[:-1])
        for author in book["authors"]
        if (name := metadata.words(author))
    )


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
        response = _http(
            requests.get,
            endpoint,
            params={"type": "search", "limit": 100, "query": value, "categories": prefs["categories"].split(",")},
            headers={"X-Api-Key": config.PROWLARR_APIKEY},
            verify=config.PROWLARR_VERIFY,
        )
        for protocol in protocols:
            try:
                entries = prowlarr.entries_from_response(response.content, protocol)
            except ValueError as e:
                raise ProviderError("Prowlarr returned an unreadable search response.") from e
            for entry in entries:
                if not _matches(entry.title, book, preferred):
                    continue
                link = entry.link
                source = urlsplit(link)
                server = urlsplit(endpoint)
                same_origin = (source.scheme, source.netloc) == (server.scheme, server.netloc)
                if not (same_origin or (protocol == prowlarr.TORRENT and source.scheme == "magnet")):
                    continue
                identity = entry.id if entry.id != entry.link else f"{entry.title}\n{entry.size}"
                key = hashlib.sha256(f"{protocol}\n{entry.indexer}\n{identity}".encode()).hexdigest()
                found[key] = {
                    "id": key,
                    "title": entry.title,
                    "protocol": protocol,
                    "link": link,
                    "indexer": entry.indexer,
                    "seeders": _number(entry.get("seeders")),
                    "size": _number(entry.size),
                }

    first = prowlarr.TORRENT if prefs["torrent_first"] else prowlarr.USENET
    return sorted(found.values(), key=lambda item: (item["protocol"] != first, -item["seeders"], item["title"]))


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
    try:
        response = requests.get(
            link,
            stream=True,
            verify=runtime.current().config.PROWLARR_VERIFY,
            allow_redirects=False,
            timeout=15,
        )
    except requests.RequestException as e:
        raise ProviderError("Could not retrieve the Prowlarr download descriptor.") from e
    with response:
        location = response.headers.get("Location", "")
        if torrent and response.is_redirect and location.startswith("magnet:"):
            return location
        if response.status_code != 200:
            raise ProviderError(f"Prowlarr download returned HTTP {response.status_code}.")
        chunks = bytearray()
        try:
            for chunk in response.iter_content(65536):
                chunks.extend(chunk)
                if len(chunks) > MAX_DESCRIPTOR:
                    raise ProviderError("Download descriptor exceeds the size limit.")
        except requests.RequestException as e:
            raise ProviderError("Could not retrieve the Prowlarr download descriptor.") from e
        return bytes(chunks)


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


def grab(book, release_id=None):
    with service.LOCK:
        book = service.get_book(book["id"])
        if service.job(book["id"]) or service.library_file(book):
            raise ValueError("This book already has an active download or a library file.")
        prefs = service.settings()
        if not (prefs["root"] and prefs["download_root"]):
            raise ValueError("Configure the ebook library and download directories first.")
        service.change(book["id"], checked_at=service.now())
        candidates = [item for item in releases(book) if not release_id or item["id"] == release_id]
        if release_id and not candidates:
            raise ValueError("This release is no longer available. Search indexers again.")
        failures = []
        attempts = {prowlarr.TORRENT: 0, prowlarr.USENET: 0}
        for item in candidates:
            protocol = item["protocol"]
            if protocol == prowlarr.TORRENT and item["seeders"] < 1 and not release_id:
                continue
            if attempts[protocol] >= 6:
                continue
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
                    return row.get("content_path")
                return None
        return None
    client = SABnzbd({})
    for row in client.list_history_slots(
        search="comicarr-ebook-" + token,
        limit=20,
    ):
        if row.get("category") != CATEGORY:
            continue
        if job["client_id"]:
            if row.get("nzo_id") != job["client_id"]:
                continue
        elif not any(
            row.get(field) in ("comicarr-ebook-" + token, "comicarr-ebook-" + token + ".nzb")
            for field in ("name", "nzb_name")
        ):
            continue
        if row.get("status") == "Failed":
            raise ValueError("SABnzbd reported a failed download.")
        if row.get("status") == "Completed":
            return row.get("storage")
    return None


def reconcile(book_id):
    with service.LOCK:
        active = service.job(book_id)
        book = service.get_book(book_id)
        if not active or not book:
            return
        try:
            path = _completed(active)
            if path:
                service.import_completed(book, path)
        except ValueError as e:
            service.change(book_id, message=str(e))
        except Exception as e:
            logger.warn(f"[EBOOKS] Could not reconcile {book_id}: {type(e).__name__}")
            service.change(book_id, message="Could not check the download client or open its completed path.")


def tick():
    if not service.settings()["root"]:
        return
    jobs = db.select_all(select(ebook_jobs.c.book_id))
    for job in jobs:
        reconcile(job["book_id"])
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
            with service.LOCK:
                book = service.get_book(item["id"])
                if book["wanted"] and book["monitored"] and service.settings()["automatic"]:
                    grab(book)
        except (ProviderError, ValueError) as e:
            service.change(item["id"], message=str(e))
        except Exception as e:
            logger.warn(f"[EBOOKS] Could not search {item['id']}: {type(e).__name__}")
            service.change(item["id"], message="Automatic ebook search failed. Check the client settings.")
