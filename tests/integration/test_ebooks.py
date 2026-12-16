#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Exercise book requests with synthetic content through the production router."""

import io
import json
from types import SimpleNamespace
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
import responses
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from comicarr.app.core import db, runtime
from comicarr.app.core.context import AppContext
from comicarr.app.core.schema import upgrade_database
from comicarr.app.core.security import COOKIE_NAME, create_session_token
from comicarr.app.ebooks import acquisition, service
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


def make_epub(*, title="The &amp; Glass Compass", isbn=ISBN, malicious_name=None, external=False):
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
        if malicious_name:
            archive.writestr(malicious_name, "fixture")
    return data.getvalue()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'fixture.db'}")
    assert upgrade_database(engine) == "0026_ebooks"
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
    mock.get(base + "/authors/OL321A.json", json={"name": AUTHOR})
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
        book = isolated.api.get("/api/ebooks").json()[0]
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
        Staged = path.with_suffix(".epub.part")
        Staged.write_bytes(b"interrupted")
        reply = isolated.api.post(url + "/import", files={"file": ("valid.epub", payload)})
        assert reply.status_code == 200 and reply.json()["available"], reply.text
        assert not Staged.exists()
        reply = isolated.api.post(url + "/import", files={"file": ("other.epub", make_epub(title="Other edition"))})
        assert reply.status_code == 422
        assert path.read_bytes() == payload
        _opds(isolated.reader, payload)
