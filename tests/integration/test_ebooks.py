#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Exercise book requests with synthetic content through the production router."""

import errno
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from types import SimpleNamespace
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
import responses
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event, update

from comicarr.app.core import db, runtime
from comicarr.app.core.context import AppContext
from comicarr.app.core.schema import upgrade_database
from comicarr.app.core.security import COOKIE_NAME, create_session_token
from comicarr.app.core.tables import ebook_jobs
from comicarr.app.ebooks import acquisition, metadata, service
from comicarr.app.main import create_app
from comicarr.app.series import service as series_service

BOOK = "OL123W"
EDITION = "OL456M"
TITLE = "The & Glass Compass"
AUTHOR = "Ada Example"
ISBN = "9780306406157"
PROWLARR = "http://prowlarr.invalid"
SAB = "http://sab.invalid"
ATOM = "{http://www.w3.org/2005/Atom}"
CREDENTIALS = ("reader", "fixture-password")


def make_epub(
    *, title="The &amp; Glass Compass", isbn=ISBN, malicious_name=None, external=False, marker=None, cover_png=None
):
    data = io.BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            """
            <container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">
            <rootfiles><rootfile full-path="Book/package.opf" media-type="application/oebps-package+xml"/></rootfiles>
            </container>""",
            compress_type=ZIP_DEFLATED,
        )
        href = "https://example.invalid/chapter.xhtml" if external else "chapter.xhtml"
        cover = (
            '<item id="cover" href="cover.png" media-type="image/png" properties="cover-image"/>' if cover_png else ""
        )
        if cover_png:
            archive.writestr("Book/cover.png", cover_png)
        archive.writestr(
            "Book/package.opf",
            f"""
            <package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book">
              <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
                <dc:title>{title}</dc:title><dc:creator>{AUTHOR}</dc:creator><dc:language>en</dc:language>
                <dc:identifier id="book">urn:isbn:{isbn}</dc:identifier>
                <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
              </metadata>
              <manifest>
                <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
                <item id="chapter" href="{href}" media-type="application/xhtml+xml"/>
                {cover}
              </manifest>
              <spine><itemref idref="chapter"/></spine>
            </package>""",
            compress_type=ZIP_DEFLATED,
        )
        archive.writestr(
            "Book/nav.xhtml",
            """
            <html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
              <head><title>Contents</title></head>
              <body><nav epub:type="toc"><ol><li><a href="chapter.xhtml">Prologue</a></li></ol></nav></body>
            </html>""",
        )
        archive.writestr(
            "Book/chapter.xhtml",
            """
            <html xmlns="http://www.w3.org/1999/xhtml">
              <head><title>Prologue</title></head><body><p>Synthetic fixture.</p></body>
            </html>""",
        )
        if marker:
            archive.writestr("Book/test-marker.txt", marker)
        if malicious_name:
            archive.writestr(malicious_name, "fixture")
    return data.getvalue()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'fixture.db'}")
    assert upgrade_database(engine) == "0029_ebook_management"
    monkeypatch.setattr(db, "get_engine", lambda: engine)
    monkeypatch.setattr(series_service, "_havetotals_cache", None)
    root = tmp_path / "ebooks"
    downloads = tmp_path / "downloads"
    root.mkdir()
    downloads.mkdir()
    config = SimpleNamespace(
        HTTP_USERNAME="owner",
        HTTP_PASSWORD="owner-fixture",
        HTTP_ROOT="/",
        OPDS_ENABLE=True,
        OPDS_USERNAME="reader",
        OPDS_PASSWORD=CREDENTIALS[1],
        OPDS_PAGESIZE=1,
        ANNUALS_ON=False,
        GRABBAG_DIR=None,
        DESTINATION_DIR=str(tmp_path / "comics"),
        ENABLE_PROWLARR=True,
        PROWLARR_HOST=PROWLARR,
        PROWLARR_APIKEY="fixture-prowlarr-key",
        PROWLARR_VERIFY=True,
        QBITTORRENT_HOST="http://torrent.invalid",
        QBITTORRENT_USERNAME="torrent",
        QBITTORRENT_PASSWORD="fixture",
        SAB_HOST=SAB,
        SAB_APIKEY="fixture-sab-key",
        SAB_VERIFY=True,
    )
    monkeypatch.setattr(runtime.current(), "config", config)
    app = create_app()
    ctx = AppContext(config=config)
    ctx.jwt_secret_key = "isolated-jwt-key-used-only-in-synthetic-tests"
    app.state.ctx = ctx
    app_client = TestClient(app, headers={"X-Requested-With": "ComicarrFrontend"})
    token = create_session_token("owner", ctx.jwt_secret_key, ctx.jwt_generation)
    app_client.cookies.set(COOKIE_NAME, token)
    reader = TestClient(app)
    try:
        assert reader.get("/api/ebooks").status_code == 401
        result = app_client.put(
            "/api/ebooks/settings",
            json={
                "root": str(root),
                "download_root": str(downloads),
                "categories": "7020",
                "torrent_first": True,
                "usenet": True,
                "automatic": True,
            },
        )
        assert result.status_code == 200, result.text
        yield SimpleNamespace(api=app_client, reader=reader, root=root, downloads=downloads, config=config)
    finally:
        app_client.close()
        reader.close()
        engine.dispose()


def _open_library(mock):
    base = "https://openlibrary.org"
    edition = {
        "key": f"/books/{EDITION}",
        "title": TITLE,
        "isbn_13": [ISBN],
        "works": [{"key": f"/works/{BOOK}"}],
        "publishers": ["Example Press"],
    }
    mock.get(base + "/isbn/" + ISBN + ".json", json=edition)
    mock.get(
        base + "/search.json",
        json={
            "docs": [{"key": f"/works/{BOOK}", "title": TITLE, "author_name": [AUTHOR]}],
        },
    )
    mock.get(
        base + f"/works/{BOOK}.json",
        json={
            "title": TITLE,
            "authors": [{"author": {"key": "/authors/OL321A"}}],
        },
    )
    mock.get(base + f"/works/{BOOK}/editions.json", json={"entries": [edition]})
    mock.get(base + f"/books/{EDITION}.json", json=edition)


def _request(api, mock):
    _open_library(mock)
    for query in ("The Glass Compass", AUTHOR, ISBN):
        search = api.get("/api/ebooks/search", params={"q": query})
        assert search.status_code == 200, search.text
        assert search.json()[0]["id"] == BOOK
    assert search.json()[0]["edition"]["isbn"] == ISBN
    editions = api.get(f"/api/ebooks/editions/{BOOK}").json()
    assert editions[0]["id"] == EDITION
    response = api.post("/api/ebooks", json={"id": BOOK, "edition_id": EDITION})
    assert response.status_code == 201, response.text
    assert response.json()["monitored"] and response.json()["wanted"]
    return f"/api/ebooks/{BOOK}"


def _indexers(mock, seeded):
    def result(protocol, url, title, seeders=None):
        return {
            "protocol": protocol,
            "downloadUrl": url,
            "guid": protocol + title,
            "title": title,
            "publishDate": "2026-01-01T00:00:00Z",
            "size": 1024,
            "indexer": "Synthetic",
            "seeders": seeders,
        }

    mock.get(
        PROWLARR + "/api/v1/search",
        json=[
            result("torrent", "magnet:?xt=urn:btih:" + "a" * 40, "Ada Example - The Glass Compass EPUB", seeded),
            result("usenet", PROWLARR + "/42/download?apikey=fixture", "The Glass Compass - Ada Example (EPUB)"),
            result("torrent", "magnet:?xt=urn:btih:" + "b" * 40, "Ada Example - The Glass Compass Audiobook EPUB", 12),
            result("torrent", "magnet:?xt=urn:btih:" + "c" * 40, "Another Writer - The Glass Compass EPUB", 30),
        ],
    )


def _opds(reader, expected, root=""):
    catalog = reader.get("/opds/ebooks")
    assert catalog.status_code == 401 and "Basic" in catalog.headers["WWW-Authenticate"]
    response = reader.get("/opds/", auth=CREDENTIALS)
    assert response.status_code == 200, response.text
    feed = ElementTree.fromstring(response.content)
    entry = next(entry for entry in feed.findall(ATOM + "entry") if entry.findtext(ATOM + "title") == "Ebooks")
    path = entry.find(ATOM + "link").get("href")
    assert path == root + "/opds/ebooks"
    listing = reader.get(path.removeprefix(root), auth=CREDENTIALS)
    assert listing.status_code == 200 and "kind=acquisition" in listing.headers["Content-Type"]
    entry = ElementTree.fromstring(listing.content).find(ATOM + "entry")
    assert entry.findtext(ATOM + "title") == TITLE
    link = entry.find(ATOM + "link")
    assert link.get("rel") == "http://opds-spec.org/acquisition"
    assert link.get("type") == "application/epub+zip"
    assert link.get("href") == root + f"/opds/ebooks/{BOOK}.epub"
    url = link.get("href").removeprefix(root)
    assert reader.get(url).status_code == 401
    assert reader.get(url, auth=("reader", "wrong")).status_code == 401
    head = reader.head(url, auth=CREDENTIALS)
    assert head.status_code == 200 and int(head.headers["Content-Length"]) == len(expected)
    reply = reader.get(url, auth=CREDENTIALS, headers={"Range": "bytes=0-63"})
    assert reply.status_code == 206 and reply.content == expected[:64]
    reply = reader.get(url, auth=CREDENTIALS)
    assert reply.content == expected
    assert reply.headers["Content-Type"] == "application/epub+zip"
    assert ".epub" in reply.headers["Content-Disposition"]


def test_torrent_preference_download_validation_and_opds(isolated, monkeypatch):
    rows = []

    class QBittorrent:
        authenticated = True

        def __init__(self):
            self.client = self

        def connect(self, *args):
            pass

        def list_torrents(self, digest):
            assert digest == "a" * 40
            return rows

        def torrents_add(self, *, urls, category, tags):
            assert urls.endswith("a" * 40)
            assert category == "comicarr-ebooks"
            rows.append({"category": category, "tags": tags, "progress": 0.1})

    monkeypatch.setattr(acquisition, "TorrentClient", QBittorrent)
    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
        _indexers(mock, seeded=6)
        releases = isolated.api.get(url + "/releases").json()
        assert [item["protocol"] for item in releases] == ["torrent", "usenet"]
        assert all("link" not in item and "fixture" not in json.dumps(item) for item in releases)
        assert isolated.api.patch(url, json={"monitored": False}).status_code == 200
        acquisition.tick()
        assert not rows
        assert isolated.api.patch(url, json={"monitored": True}).status_code == 200
        acquisition.tick()
        assert len(rows) == 1
        assert isolated.api.post(url + "/grab", json={}).status_code == 409
        source = isolated.downloads / "job"
        source.mkdir()
        (source / "bad.epub").write_bytes(make_epub(isbn="9780143127741"))
        payload = make_epub()
        (source / "right.epub").write_bytes(payload)
        rows[0].update(progress=1, amount_left=0, content_path=str(source))
        # Reconciliation reads only the durable job and client, as it would after a restart.
        acquisition.tick()
        book = isolated.api.get("/api/ebooks").json()["items"][0]
        assert book["available"] and not book["wanted"] and book["download"] is None
        assert isolated.api.get(url + "/file").content == payload
        assert (source / "right.epub").read_bytes() == payload
        assert (isolated.root / f"{BOOK}.epub").read_bytes() == payload
        assert list(isolated.root.iterdir()) == [isolated.root / f"{BOOK}.epub"]
        _opds(isolated.reader, payload)
        isolated.config.HTTP_ROOT = "/comicarr"
        _opds(isolated.reader, payload, "/comicarr")


def test_sab_fallback_recovers_unacknowledged_submission(isolated):
    payload = make_epub()
    done = isolated.downloads / "book.epub"
    done.write_bytes(payload)
    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
        _indexers(mock, seeded=0)
        mock.get(PROWLARR + "/42/download?apikey=fixture", body=b'<?xml version="1.0"?><nzb></nzb>')
        # Simulate the client accepting the upload but the acknowledgement being lost.
        mock.post(SAB + "/api", body=requests_error())
        reply = isolated.api.post(url + "/grab", json={})
        assert reply.status_code == 502 and "awaiting confirmation" in reply.text
        job = service.job(BOOK)
        assert job["protocol"] == "usenet"
        assert job["client_id"] is None
        assert b"comicarr-ebooks" in mock.calls[-1].request.body
        mock.get(
            SAB + "/api",
            json={
                "history": {
                    "slots": [
                        {"category": "comicarr-ebooks", "name": "other", "storage": str(done), "status": "Completed"},
                        {
                            "category": "comicarr-ebooks",
                            "name": "comicarr-ebook-" + job["token"],
                            "nzo_id": "fixture",
                            "storage": str(done),
                            "status": "Completed",
                        },
                    ]
                }
            },
        )
        assert isolated.api.post(url + "/check").json()["available"]
        _opds(isolated.reader, payload)


def requests_error():
    from requests import ConnectionError

    return ConnectionError("synthetic acknowledgement loss")


def test_upload_refuses_unsafe_or_unmatched_content_and_recovers_install(isolated):
    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
        for payload in [
            b"not an epub",
            make_epub(malicious_name="../escape.xhtml"),
            make_epub(external=True),
            make_epub(isbn="9780143127741"),
        ]:
            reply = isolated.api.post(url + "/import", files={"file": ("untrusted.epub", payload)})
            assert reply.status_code == 422, reply.text
            assert not list(isolated.root.iterdir())
        payload = make_epub()
        path = isolated.root / f"{BOOK}.epub"
        path.write_bytes(payload)  # Simulate interruption after installing bytes, before committing SQLite.
        reply = isolated.api.post(url + "/import", files={"file": ("valid.epub", payload)})
        assert reply.status_code == 200 and reply.json()["available"], reply.text
        assert list(isolated.root.iterdir()) == [path]
        reply = isolated.api.post(url + "/import", files={"file": ("other.epub", make_epub(title="Other edition"))})
        assert reply.status_code == 422
        assert path.read_bytes() == payload
        _opds(isolated.reader, payload)


def _job(protocol="torrent"):
    with db.get_engine().begin() as conn:
        conn.execute(
            ebook_jobs.insert().values(
                book_id=BOOK,
                token="fixture-token",
                protocol=protocol,
                title="Synthetic release",
                client_id="a" * 40 if protocol == "torrent" else None,
                next_check_at=service.now(),
            )
        )


def test_reconcile_validates_once_and_parks_corrupt_download(isolated, monkeypatch):
    from comicarr.app.ebooks import epub

    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
    _job()
    valid = make_epub()
    done = isolated.downloads / "corrupt.epub"
    done.write_bytes(valid.replace(b"Synthetic", b"Connected"))
    polls, integrity_checks = [], []
    original = epub.ZipFile.testzip

    def poll(job):
        polls.append(job["token"])
        return True, str(done)

    def testzip(archive):
        integrity_checks.append(archive.filename)
        return original(archive)

    monkeypatch.setattr(acquisition, "_completed", poll)
    monkeypatch.setattr(epub.ZipFile, "testzip", testzip)
    acquisition.tick()
    assert service.job(BOOK)["next_check_at"] is None
    assert len(polls) == len(integrity_checks) == 1
    assert not list(isolated.root.iterdir())
    acquisition.tick()
    assert len(polls) == len(integrity_checks) == 1

    done.write_bytes(valid)
    repaired = isolated.api.post(url + "/check")
    assert repaired.status_code == 200 and repaired.json()["available"], repaired.text
    assert len(polls) == len(integrity_checks) == 2


def test_missing_job_parks_and_can_be_cleared(isolated, monkeypatch):
    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
    _job()
    calls = []

    def missing(job):
        calls.append(job["token"])
        return False, None

    monkeypatch.setattr(acquisition, "_completed", missing)
    acquisition.reconcile(BOOK)
    assert service.job(BOOK)["missing_since"]
    assert service.get_book(BOOK)["message"].startswith("Waiting")
    acquisition.tick()
    assert len(calls) == 1
    earlier = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat(timespec="seconds")
    with db.get_engine().begin() as conn:
        conn.execute(update(ebook_jobs).values(missing_since=earlier, next_check_at=earlier))
    acquisition.tick()
    assert len(calls) == 2
    assert service.job(BOOK)["next_check_at"] is None
    row = isolated.api.get("/api/ebooks").json()["items"][0]
    assert row["download"]["needs_review"]
    acquisition.tick()
    assert len(calls) == 2
    assert isolated.api.delete(url + "/download").json()["download"] is None


def test_book_claim_does_not_block_unrelated_books_or_allow_root_changes(isolated, monkeypatch):
    waiting, release = Event(), Event()

    def lookup(book_id, _edition):
        if book_id == BOOK:
            waiting.set()
            assert release.wait(5)
        return book_id, [AUTHOR], None

    monkeypatch.setattr(metadata, "lookup", lookup)
    replacement = isolated.root.parent / "replacement"
    replacement.mkdir()
    with ThreadPoolExecutor(max_workers=2) as pool:
        blocked = pool.submit(isolated.api.post, "/api/ebooks", json={"id": BOOK})
        try:
            assert waiting.wait(5)
            response = pool.submit(isolated.api.post, "/api/ebooks", json={"id": "OL9W"}).result(timeout=3)
            assert response.status_code == 201
            assert isolated.api.post("/api/ebooks", json={"id": BOOK}).status_code == 409
            conflict = isolated.api.put("/api/ebooks/settings", json={**service.settings(), "root": str(replacement)})
            assert conflict.status_code == 409
        finally:
            release.set()
        assert blocked.result(timeout=3).status_code == 201


def test_publication_falls_back_to_native_no_clobber(isolated, monkeypatch):
    from comicarr.app.common import publication

    def no_hardlinks(*_args, **_kwargs):
        raise OSError(errno.EOPNOTSUPP, "fixture filesystem does not support hard links")

    monkeypatch.setattr(publication.os, "link", no_hardlinks)
    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
    original = make_epub()
    reply = isolated.api.post(url + "/import", files={"file": ("sample.epub", original)})
    assert reply.status_code == 200 and reply.json()["available"], reply.text
    with pytest.raises(FileExistsError):
        staging = isolated.root / "different.part"
        staging.write_bytes(b"competing payload")
        publication.publish(staging, isolated.root / f"{BOOK}.epub")
    assert (isolated.root / f"{BOOK}.epub").read_bytes() == original

    def attempt(path):
        try:
            publication.publish(path, destination)
            return True
        except FileExistsError:
            return False

    candidates = [isolated.root / "one.part", isolated.root / "two.part"]
    for path in candidates:
        path.write_text(path.name)
    destination = isolated.root / "competing.epub"
    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = list(pool.map(attempt, candidates))
    assert winners.count(True) == 1
    assert destination.read_text() == candidates[winners.index(True)].name


def test_cloud_results_deduplicate_and_mark_uncertain_titles_for_review(isolated, monkeypatch):
    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
        base = {
            "protocol": "torrent",
            "publishDate": "2026-01-01T00:00:00Z",
            "downloadUrl": PROWLARR + "/42/download",
            "seeders": 2,
            "size": 1024,
        }

        def release(indexer, guid, title, **fields):
            return {**base, "indexer": indexer, "guid": guid, "title": title, **fields}

        mock.get(
            PROWLARR + "/api/v1/search",
            json=[
                release("Tracker 1", "x", "The Glass Compass Ada Example EPUB", infoHash="a" * 40),
                release(
                    "Tracker 2",
                    "y",
                    "The Glass Compass Ada Example EPUB",
                    seeders=5,
                    magnetUrl="magnet:?xt=urn:btih:" + "A" * 40,
                ),
                release("Tracker 3", "z", "The Glass Compass Ada Example EPUB", seeders=9, infoHash="malformed"),
                release("Tracker 4", "w", "The Glass Compass Ada Example EPUB", seeders=7),
                release("Tracker 5", "sequel", "The Glass Compass Returns Ada Example EPUB"),
                release("Tracker 5", "edition", "The Glass Compass Ada Example EPUB 9780143127741"),
                release("Tracker 5", "format", "The Glass Compass Ada Example"),
            ],
        )
        result = isolated.api.get(url + "/releases").json()
        assert [item["indexer"] for item in result if item["eligible"]] == ["Tracker 3", "Tracker 4", "Tracker 2"]
        assert len(result) == 5 and sum(not row["eligible"] for row in result) == 2
        assert all("9780143127741" not in row["title"] for row in result)
        monkeypatch.setattr(acquisition, "MAX_SEARCH_RESPONSE", 32)
        reply = isolated.api.get(url + "/releases")
        assert reply.status_code == 502 and "size limit" in reply.text


def test_paged_library_and_catalog_bound_reads(isolated, monkeypatch):
    monkeypatch.setattr(metadata, "lookup", lambda book_id, _: ("The & Glass Compass", [AUTHOR], None))
    for book_id in ("OL1W", "OL2W", "OL3W"):
        assert isolated.api.post("/api/ebooks", json={"id": book_id}).status_code == 201
        assert (
            isolated.api.post(
                f"/api/ebooks/{book_id}/import",
                files={
                    "file": ("book.epub", make_epub(marker=book_id)),
                },
            ).status_code
            == 200
        )
    queries = []
    engine = db.get_engine()

    def count(_, __, statement, *args):
        queries.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        page = isolated.api.get("/api/ebooks", params={"limit": 2, "q": AUTHOR}).json()
        assert [row["id"] for row in page["items"]] == ["OL1W", "OL2W"]
        assert page["next_offset"] == 2 and len(queries) == 2
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert page["total"] == 3
    assert isolated.api.get("/api/ebooks/OL1W").json() == page["items"][0]
    assert isolated.api.patch("/api/ebooks/OL1W", json={"monitored": False}).is_success
    assert isolated.api.get("/api/ebooks?monitored=false").json()["total"] == 1
    assert isolated.api.get("/api/ebooks?downloading=true").json()["total"] == 0
    assert isolated.api.get("/api/ebooks?offset=20").json()["total"] == 3
    service.change("OL3W", authors='["Zebra"]')
    assert isolated.api.get("/api/ebooks?sort=authors&desc=true&limit=1").json()["items"][0]["id"] == "OL3W"
    first = isolated.reader.get("/opds/ebooks", auth=CREDENTIALS)
    next_href = ElementTree.fromstring(first.content).find(f"{ATOM}link[@rel='next']").get("href")
    second = isolated.reader.get(next_href, auth=CREDENTIALS)
    assert ElementTree.fromstring(second.content).findtext(f"{ATOM}entry/{ATOM}id").endswith("OL2W")
    assert len(ElementTree.fromstring(second.content).findall(ATOM + "entry")) == 1


def test_recovers_sab_queue_id_and_parks_failed_job(isolated):
    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
        _job("usenet")
        name = "comicarr-ebook-fixture-token"
        by_mode = responses.matchers.query_param_matcher
        mock.get(
            SAB + "/api", json={"history": {"slots": []}}, match=[by_mode({"mode": "history"}, strict_match=False)]
        )
        mock.get(
            SAB + "/api",
            json={
                "queue": {
                    "slots": [
                        {"cat": "comicarr-ebooks", "filename": name, "nzo_id": "recognized"},
                    ]
                }
            },
            match=[by_mode({"mode": "queue", "search": name}, strict_match=False)],
        )
        reply = isolated.api.post(url + "/check")
        assert reply.status_code == 200 and not reply.json()["download"]["needs_review"], reply.text
        assert service.job(BOOK)["client_id"] == "recognized"
        mock.replace(
            "GET",
            SAB + "/api",
            json={
                "history": {
                    "slots": [
                        {"category": "comicarr-ebooks", "nzo_id": "recognized", "status": "Failed"},
                    ]
                }
            },
            match=[by_mode({"mode": "history"}, strict_match=False)],
        )
        assert isolated.api.post(url + "/check").json()["download"]["needs_review"]
        assert service.job(BOOK)["next_check_at"] is None


def test_malformed_open_library_work_returns_controlled_error(isolated):
    with responses.RequestsMock() as mock:
        mock.get("https://openlibrary.org/isbn/" + ISBN + ".json", json={"works": []})
        reply = isolated.api.get("/api/ebooks/search", params={"q": ISBN})
        assert reply.status_code == 502 and "metadata" in reply.text
        mock.get("https://openlibrary.org/works/" + BOOK + ".json", json={"title": None})
        reply = isolated.api.post("/api/ebooks", json={"id": BOOK})
        assert reply.status_code == 502 and not service.get_book(BOOK)


def test_upgrade_enables_recovery_for_an_existing_ebook_job(tmp_path):
    from sqlalchemy import text

    from alembic import command
    from comicarr.app.core.schema import alembic_config

    engine = create_engine(f"sqlite:///{tmp_path / 'old-ebooks.db'}")
    try:
        assert upgrade_database(engine) == "0029_ebook_management"
        command.downgrade(alembic_config(engine), "0026_ebooks")
        with engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO ebook_jobs (book_id, token, protocol, title, client_id)
                VALUES ('OL123W', 'previous-tag', 'torrent', 'Synthetic release', 'fixture-id')
            """)
            )
        assert upgrade_database(engine) == "0029_ebook_management"
        with engine.connect() as conn:
            row = conn.execute(ebook_jobs.select()).mappings().one()
            assert row["client_id"] == "fixture-id" and row["token"] == "previous-tag"
            assert row["next_check_at"] < service.now() and row["missing_since"] is None
    finally:
        engine.dispose()


def test_opds_stale_window_emits_selectable_navigation(isolated, monkeypatch):
    from comicarr.app.core.tables import ebooks

    with db.get_engine().begin() as conn:
        conn.execute(
            ebooks.insert(),
            [
                {
                    "id": f"OL{i}W",
                    "title": f"Stale {i:02}",
                    "authors": "[]",
                    "monitored": 1,
                    "wanted": 0,
                    "imported_at": service.now(),
                }
                for i in range(50)
            ],
        )
    monkeypatch.setattr(metadata, "lookup", lambda *_: ("Valid book", [AUTHOR], None))
    valid_book = "OL100W"
    assert isolated.api.post("/api/ebooks", json={"id": valid_book}).status_code == 201
    # Keep a title which sorts after the stale rows, with matching EPUB metadata.
    valid_payload = make_epub(title="Valid book")
    assert (
        isolated.api.post(
            f"/api/ebooks/{valid_book}/import",
            files={
                "file": ("sample.epub", valid_payload),
            },
        ).status_code
        == 200
    )
    isolated.config.OPDS_PAGESIZE = 100
    first = isolated.reader.get("/opds/ebooks", auth=CREDENTIALS)
    feed = ElementTree.fromstring(first.content)
    next_href = feed.find(f"{ATOM}link[@rel='next']").get("href")
    entry = feed.find(ATOM + "entry")
    assert entry.findtext(ATOM + "title") == "More ebooks"
    assert entry.find(ATOM + "link").get("href") == next_href
    assert "application/atom+xml" in entry.find(ATOM + "link").get("type")
    second = isolated.reader.get(next_href, auth=CREDENTIALS)
    link = ElementTree.fromstring(second.content).find(f"{ATOM}entry/{ATOM}link")
    assert link.get("type") == "application/epub+zip"
    assert isolated.reader.get(link.get("href"), auth=CREDENTIALS).content == valid_payload
    first = isolated.api.get("/api/ebooks", params={"limit": 50, "available": True}).json()
    assert first["items"] == [] and first["next_offset"] == 50
    second = isolated.api.get(
        "/api/ebooks", params={"offset": first["next_offset"], "limit": 50, "available": True}
    ).json()
    assert second["items"][0]["id"] == valid_book


def test_supplementary_isbn_search_failure_keeps_title_results(isolated):
    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
        endpoint = PROWLARR + "/api/v1/search"
        match = responses.matchers.query_param_matcher
        mock.get(
            endpoint,
            json=[
                {
                    "protocol": "torrent",
                    "downloadUrl": "magnet:?xt=urn:btih:" + "a" * 40,
                    "guid": "fixture",
                    "title": "The Glass Compass Ada Example EPUB",
                    "publishDate": "2026-01-01T00:00:00Z",
                    "size": 1024,
                    "seeders": 5,
                },
            ],
            match=[match({"query": TITLE + " " + AUTHOR}, strict_match=False)],
        )
        mock.get(endpoint, status=503, match=[match({"query": ISBN}, strict_match=False)])
        reply = isolated.api.get(url + "/releases")
        assert reply.status_code == 200 and len(reply.json()) == 1, reply.text


def test_editions_preserve_valid_rows_with_optional_malformed_fields(isolated):
    with responses.RequestsMock() as mock:
        mock.get(
            f"https://openlibrary.org/works/{BOOK}/editions.json",
            json={
                "entries": [
                    None,
                    {"key": "/books/BAD", "title": "Bad identifier"},
                    {
                        "key": f"/books/{EDITION}",
                        "title": "Valid edition",
                        "isbn_13": None,
                        "isbn_10": ["0306406152", None],
                        "publishers": [1, "Example Press"],
                        "publish_date": [],
                    },
                ]
            },
        )
        reply = isolated.api.get(f"/api/ebooks/editions/{BOOK}")
        assert reply.status_code == 200 and reply.json() == [
            {"id": EDITION, "title": "Valid edition", "isbn": ISBN, "publisher": "Example Press", "published": None},
        ]


def _preview_upload(api, payload):
    reply = api.post("/api/ebooks/files/preview", files={"file": ("sample.epub", payload)})
    assert reply.status_code == 200, reply.text
    return reply.json()


def _commit_upload(api, payload, digest, **fields):
    return api.post(
        "/api/ebooks/files/import", files={"file": ("sample.epub", payload)}, data={"sha256": digest, **fields}
    )


def test_upload_adopts_without_provider_and_is_repeatable(isolated):
    payload = make_epub()
    preview = _preview_upload(isolated.api, payload)
    assert preview["title"] == TITLE and preview["isbns"] == [ISBN] and preview["matches"] == []
    assert not list(isolated.root.iterdir())
    changed = _commit_upload(isolated.api, make_epub(title="Other"), preview["sha256"])
    assert changed.status_code == 409 and not list(isolated.root.iterdir())
    installed = _commit_upload(isolated.api, payload, preview["sha256"])
    assert installed.status_code == 200, installed.text
    book = installed.json()["book"]
    assert book["id"].startswith("local-") and book["available"] and not book["wanted"]
    assert book["edition"]["isbn"] == ISBN and book["language"] == "en"
    assert (isolated.root / f"{book['id']}.epub").read_bytes() == payload
    again = _commit_upload(isolated.api, payload, preview["sha256"])
    assert again.json()["duplicate"] and again.json()["book"]["id"] == book["id"]
    assert _preview_upload(isolated.api, payload)["exact_id"] == book["id"]
    opds = isolated.reader.get("/opds/ebooks", auth=CREDENTIALS)
    href = ElementTree.fromstring(opds.content).find(f"{ATOM}entry/{ATOM}link").get("href")
    assert isolated.reader.get(href, auth=CREDENTIALS).content == payload


def test_upload_matches_request_and_requires_review_for_different_file(isolated):
    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
    payload = make_epub()
    preview = _preview_upload(isolated.api, payload)
    assert preview["suggested_id"] == BOOK
    attached = _commit_upload(isolated.api, payload, preview["sha256"])
    assert attached.status_code == 200 and attached.json()["book"]["id"] == BOOK
    different = make_epub(isbn="9780143127741")
    review = _preview_upload(isolated.api, different)
    assert review["suggested_id"] is None and review["matches"][0]["id"] == BOOK
    assert _commit_upload(isolated.api, different, review["sha256"]).status_code == 409
    assert _commit_upload(isolated.api, different, review["sha256"], book_id=BOOK).status_code == 409
    separated = _commit_upload(isolated.api, different, review["sha256"], separate="true")
    assert separated.status_code == 200 and separated.json()["book"]["id"].startswith("local-")
    assert isolated.api.get(url + "/file").content == payload


def _png(color):
    data = io.BytesIO()
    Image.new("RGB", (40, 60), color).save(data, "PNG")
    return data.getvalue()


def test_local_request_metadata_covers_opds_search_and_recoverable_removal(isolated):
    response = isolated.api.post(
        "/api/ebooks/local",
        json={
            "title": TITLE,
            "authors": [AUTHOR],
            "isbn": ISBN,
        },
    )
    assert response.status_code == 201 and response.json()["wanted"], response.text
    book_id = response.json()["id"]
    url = f"/api/ebooks/{book_id}"
    payload = make_epub(cover_png=_png("red"))
    review = _preview_upload(isolated.api, payload)
    assert review["suggested_id"] == book_id
    installed = _commit_upload(isolated.api, payload, review["sha256"])
    assert installed.json()["book"]["has_cover"]
    cover_url = url + "/cover"
    original = isolated.api.get(cover_url)
    assert original.headers["Content-Type"] == "image/jpeg"
    assert isolated.api.put(cover_url, files={"file": ("bad.png", b"not an image")}).status_code == 409
    updated = isolated.api.put(cover_url, files={"file": ("blue.png", _png("blue"))})
    assert updated.json()["has_custom_cover"] and isolated.api.get(cover_url).content != original.content
    assert not isolated.api.delete(cover_url).json()["has_custom_cover"]
    assert isolated.api.get(cover_url).content == original.content
    result = isolated.api.put(
        url + "/metadata",
        json={
            "title": "Compass, revised catalogue title",
            "authors": [AUTHOR],
            "isbn": ISBN,
            "language": "en",
            "description": "Edited catalogue notes.",
            "publisher": "Example Press",
        },
    )
    assert result.status_code == 200 and result.json()["description"] == "Edited catalogue notes.", result.text
    assert isolated.api.get(url + "/file").content == payload
    feed = ElementTree.fromstring(isolated.reader.get("/opds/ebooks", auth=CREDENTIALS).content)
    search_url = feed.find(f"{ATOM}link[@rel='search']").get("href")
    descriptor = isolated.reader.get(search_url, auth=CREDENTIALS)
    assert isolated.reader.get(search_url).status_code == 401
    namespace = "{http://a9.com/-/spec/opensearch/1.1/}"
    template = ElementTree.fromstring(descriptor.content).find(namespace + "Url").get("template")
    results = isolated.reader.get(template.replace("{searchTerms}", "revised"), auth=CREDENTIALS)
    entry = ElementTree.fromstring(results.content).find(ATOM + "entry")
    assert entry.findtext(ATOM + "title") == "Compass, revised catalogue title"
    image = entry.find(f"{ATOM}link[@rel='http://opds-spec.org/image']").get("href")
    assert isolated.reader.get(image).status_code == 401
    assert isolated.reader.get(image, auth=CREDENTIALS).content == original.content
    removed = isolated.api.delete(url)
    assert removed.status_code == 200 and removed.json()["archive"].startswith(".removed/"), removed.text
    assert (isolated.root / removed.json()["archive"]).read_bytes() == payload
    assert isolated.api.get(url + "/file").status_code == 404
    assert isolated.reader.get(image, auth=CREDENTIALS).status_code == 404


def test_redirect_requires_explicit_host_and_keeps_sab_submission_bounded(isolated, monkeypatch):
    from comicarr.app.ebooks import descriptor

    requested = []

    def external(target, limit):
        requested.append((target.hostname, target.query, limit))
        return b'<?xml version="1.0"?><nzb></nzb>'

    monkeypatch.setattr(descriptor, "fetch", external)
    with responses.RequestsMock() as mock:
        url = _request(isolated.api, mock)
        _indexers(mock, seeded=0)
        mock.get(
            PROWLARR + "/42/download?apikey=fixture",
            status=307,
            headers={
                "Location": "https://download.example.org/book?key=provider-credential",
            },
        )
        result = isolated.api.post(url + "/grab", json={})
        assert "allowlist" in result.json()["message"] and not requested
        settings = {**service.settings(), "descriptor_hosts": "download.example.org"}
        assert isolated.api.put("/api/ebooks/settings", json=settings).status_code == 200
        mock.post(SAB + "/api", json={"status": True, "nzo_ids": ["fixture-accepted"]})
        result = isolated.api.post(url + "/grab", json={})
        assert result.status_code == 200 and result.json()["download"]["protocol"] == "usenet"
        assert requested == [("download.example.org", "key=provider-credential", acquisition.MAX_DESCRIPTOR)]
        assert "provider-credential" not in result.text


def test_descriptor_pins_public_ip_and_refuses_private_dns(monkeypatch):
    from comicarr.app.ebooks import descriptor

    name = "download.example.org"
    target = descriptor.provider_target(f"https://{name}/fixture?key=provider-credential", name)
    assert descriptor.provider_target(f"https://{name}.example/fixture", name) is None
    assert descriptor.provider_target(f"https://user@{name}/fixture", name) is None
    assert descriptor.provider_target(f"http://{name}/fixture", name) is None
    assert descriptor.provider_target(f"https://{name}:999/fixture", name) is None
    observed = []

    class Connection:
        def __init__(self, host, ip):
            observed.append((host, ip))

        def request(self, method, path):
            observed.append((method, path))

        def getresponse(self):
            return SimpleNamespace()

        def close(self):
            pass

    monkeypatch.setattr(descriptor, "_PinnedHttps", Connection)
    monkeypatch.setattr(descriptor.socket, "getaddrinfo", lambda *args, **kwargs: [(0, 0, 0, "", ("127.0.0.1", 443))])
    with pytest.raises(descriptor.DescriptorError, match="public"):
        descriptor.fetch(target, 10)
    assert not observed
    monkeypatch.setattr(descriptor.socket, "getaddrinfo", lambda *args, **kwargs: [(0, 0, 0, "", ("8.8.8.8", 443))])

    class Response(io.BytesIO):
        status = 200

    monkeypatch.setattr(Connection, "getresponse", lambda self: Response(b"oversized payload"))
    with pytest.raises(descriptor.DescriptorError, match="limit"):
        descriptor.fetch(target, 10)
    assert observed == [(name, "8.8.8.8"), ("GET", "/fixture?key=provider-credential")]


@pytest.mark.parametrize("as_redirect", [False, True])
def test_torrent_descriptor_accepts_prowlarr_magnet_payload_or_redirect(isolated, as_redirect):
    link = PROWLARR + "/42/download"
    magnet = "magnet:?xt=urn:btih:" + "a" * 40
    with responses.RequestsMock() as mock:
        if as_redirect:
            mock.get(link, status=302, headers={"Location": magnet})
        else:
            mock.get(link, body=magnet)
        assert acquisition._descriptor(link, torrent=True) == magnet


def test_comic_search_falls_back_to_a_verified_english_graphic_edition(isolated, monkeypatch, tmp_path):
    from sqlalchemy import select

    from comicarr.app.core.tables import comics, issues
    from comicarr.app.metadata import gcd, openlibrary_comics
    from comicarr.app.search import mb

    base = "https://openlibrary.org"
    work = "OL151071W"
    edition = "OL16188898M"
    identifier = f"olc-{work}-{edition}"
    documented = {
        "key": f"/works/{work}",
        "title": "Tintin au Tibet",
        "author_name": ["Hergé"],
        "first_publish_year": 1960,
        "subject_key": ["bandes_dessinées"],
        "editions": {"docs": [{"key": f"/books/{edition}", "title": "Tintin in Tibet", "language": ["eng"]}]},
    }
    unrelated = dict(documented, key="/works/OL9999W", subject_key=["fiction"])
    monkeypatch.setattr(gcd, "search", lambda *_args, **_kwargs: {"pagination": {"total": 0}})
    monkeypatch.setattr(mb, "findComic", lambda *_args, **_kwargs: {"results": []})
    comics_root = tmp_path / "graphic-library"
    comics_root.mkdir()
    monkeypatch.setattr(openlibrary_comics.location, "default_series_location", lambda _: str(comics_root))

    with responses.RequestsMock() as mock:
        mock.get(f"{base}/search.json", json={"docs": [unrelated, documented]})
        mock.get(
            f"{base}/books/{edition}.json",
            json={
                "key": f"/books/{edition}",
                "title": "Tintin in Tibet",
                "languages": [{"key": "/languages/eng"}],
                "works": [{"key": f"/works/{work}"}],
            },
        )
        result = isolated.api.post("/api/search/comics", json={"name": "Tintin"}).json()
        assert [(row["name"], row["comicid"], row["in_library"]) for row in result["results"]] == [
            ("Tintin in Tibet", identifier, False)
        ]
        for _ in range(2):
            added = isolated.api.post("/api/search/add", json={"id": identifier})
            assert added.json()["success"], added.text
        result = isolated.api.post("/api/search/comics", json={"name": "Tintin"}).json()
        assert result["results"][0]["in_library"]
    tracked = db.select_one(select(comics).where(comics.c.ComicID == identifier))
    assert tracked["ContentType"] == "comic" and tracked["MetadataSource"] == "openlibrary"
    entries = db.select_all(select(issues).where(issues.c.ComicID == identifier))
    assert [(entry["Issue_Number"], entry["IssueName"]) for entry in entries] == [("1", "Tintin in Tibet")]


def test_public_comic_series_adds_original_issues_and_preserves_holdings_on_refresh(isolated, monkeypatch, tmp_path):
    from sqlalchemy import select

    from comicarr.app.core.tables import comics, issues
    from comicarr.app.metadata import gcd
    from comicarr.app.search import mb

    monkeypatch.setattr(mb, "findComic", lambda *_args, **_kwargs: {"results": []})
    gcd._get.cache_clear()
    monkeypatch.setattr(gcd, "_cooldown_until", 0)
    root = tmp_path / "comics"
    root.mkdir()
    series = {
        "id": 5172,
        "name": "Example Serial",
        "year_began": 1986,
        "publisher": {"name": "Example Press"},
        "issue_count": 4,
    }
    names = [(71, "1"), (72, "1 [2nd Printing]"), (73, "2"), (74, "3")]
    originals = [
        {"id": issue_id, "series": {"id": 5172}, "number": number, "on_sale_date": "1986-05-13", "variant_of": None}
        for issue_id, number in names
    ]
    first_page = gcd.BASE + "/issues/"
    next_page = first_page + "?series=5172&variant_of=false&page=2"
    with responses.RequestsMock() as mock:
        mock.get(gcd.BASE + "/series/", json={"count": 1, "next": None, "results": [series]})
        mock.get(gcd.BASE + "/series/5172/", json={**series, "active_issue_ids": [71, 72, 73, 74, 75]})
        mock.get(
            first_page,
            match=[
                responses.matchers.query_param_matcher({"series": "5172", "variant_of": "false", "page_size": "200"})
            ],
            json={"count": 4, "next": next_page, "results": originals[:2]},
        )
        page2 = mock.get(next_page, json={"count": 4, "next": None, "results": originals[2:3]})

        for query in ("Example Serial", "https://www.comics.org/series/5172/"):
            found = isolated.api.post("/api/search/comics", json={"name": query})
            assert found.status_code == 200 and found.json()["results"][0]["comicid"] == "gcd-5172"
            assert found.json()["results"][0]["metadata_source"] == "gcd"
        payload = {"id": "gcd-5172", "folder": str(root / "Example Serial")}
        incomplete = isolated.api.post("/api/search/add", json=payload)
        assert not incomplete.is_success
        assert db.select_one(select(comics).where(comics.c.ComicID == "gcd-5172")) is None

        mock.remove(page2)
        mock.get(next_page, json={"count": 4, "next": None, "results": originals[2:]})
        gcd._get.cache_clear()
        added = isolated.api.post("/api/search/add", json=payload)
        assert added.is_success and added.json()["success"], added.text
        tracked = isolated.api.get("/api/series/gcd-5172").json()
        assert tracked["comic"][0]["Total"] == 3
        assert tracked["providerLinks"][0]["url"] == "https://www.comics.org/series/5172/"
        assert sorted((row["number"], row["id"]) for row in tracked["issues"]) == [
            ("1", "gcd-71"),
            ("2", "gcd-73"),
            ("3", "gcd-74"),
        ]
        db.upsert("issues", {"Status": "Downloaded", "Location": "held.cbz"}, {"IssueID": "gcd-71"})
        db.upsert("comics", {"Have": 1, "Status": "Paused"}, {"ComicID": "gcd-5172"})
        from comicarr.app.series import service as series_service

        assert series_service.refresh_comic(SimpleNamespace(), "gcd-5172")["success"]
        state = db.select_one(select(comics).where(comics.c.ComicID == "gcd-5172"))
        held = db.select_one(select(issues).where(issues.c.IssueID == "gcd-71"))
        assert (state["Have"], state["Status"]) == (1, "Paused")
        assert (held["Location"], held["Status"]) == ("held.cbz", "Downloaded")
    gcd._get.cache_clear()
