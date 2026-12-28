#  Copyright (C) 2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

"""Read a torrent's state from whichever client is configured.

One normalised shape for all five clients, so callers stop reading
client-specific keys. Every client's own ``get_torrent`` returns something
different -- Deluge speaks libtorrent field names, qBittorrent returns raw Web
API payloads, uTorrent returns a subset -- and only rTorrent and Deluge were
ever wired into the monitor path. A torrent snatched through any of the other
three could not be monitored or recovered at all.

The distinction this module exists to preserve is **unreachable** (the client
did not answer) versus **absent** (the client answered and does not have this
hash). Collapsing them makes recovery abandon live downloads, so every failure
path here is explicit about which one it is.

Note that all five adapters report a connection failure as a *truthy*
``{"status": False, ...}`` mapping, so the common ``if not client.connect(...)``
idiom silently treats a dead client as connected. Everything here routes through
``normalize_connection_result``.
"""

import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from comicarr.app.core import logger, runtime
from comicarr.app.downloads.pp_commands import PostProcessCommandError, validate_mapped_path
from comicarr.app.downloads.torrent.contracts import normalize_connection_result
from comicarr.app.imports.scanutil import COMIC_EXTENSIONS

_TORRENT_FIELDS = (
    "hash",
    "name",
    "folder",
    "completed",
    "files",
    "label",
    "total_filesize",
    "upload_total",
    "download_total",
    "ratio",
    "time_started",
)


def unreachable(reason):
    """The configured client could not be queried. Never means 'not present'."""
    return {"reachable": False, "found": False, "reason": str(reason)}


def absent(torrent_hash):
    """The client answered and does not hold this hash."""
    return {"reachable": True, "found": False, "hash": torrent_hash}


def _found(torrent_hash, finished_waiting=(), **fields):
    result = {"reachable": True, "found": True, "hash": torrent_hash}
    if finished_waiting:
        result["finished_waiting"] = finished_waiting
    for key in _TORRENT_FIELDS:
        result.setdefault(key, fields.get(key))
    return result


_DOWNLOADER_ROUTES = {
    1: "utorrent",
    2: "rtorrent",
    3: "transmission",
    4: "deluge",
    5: "qbittorrent",
}


def route_for_downloader(downloader):
    """Route for a TORRENT_DOWNLOADER value, or None when nothing can be polled."""
    try:
        return _DOWNLOADER_ROUTES.get(int(downloader or 0))
    except (TypeError, ValueError):
        return None


def is_monitorable_downloader(downloader):
    """Whether a TORRENT_DOWNLOADER value yields an identity ``probe()`` can poll.

    The snatched-queue producer (``comicarr/app/search/engine.py``) and the consumer that
    drains it (the ``sn_pool`` worker) must agree on this, or
    releases pile up on a queue nothing reads.
    """
    return route_for_downloader(downloader) is not None


def configured_route():
    """Return the torrent client route in use, or None when none is monitorable."""
    if runtime.current().use_rtorrent:
        return "rtorrent"
    if runtime.current().use_deluge:
        return "deluge"
    if runtime.current().use_qbittorrent:
        return "qbittorrent"
    if runtime.current().use_transmission:
        return "transmission"
    if runtime.current().use_utorrent:
        return "utorrent"
    return None


def _finished_among(waiting, rows, read):
    """Which of ``waiting`` the client's own list shows as finished.

    Good only for choosing what to probe next, so a row that cannot be read
    counts as unfinished. ``read`` returns a row's hash and whether it is done.
    """
    finished = set()
    for row in rows:
        try:
            torrent_hash, done = read(row)
            if done:
                finished.add(torrent_hash.lower())
        except Exception:
            continue
    return finished.intersection(waiting)


def _probe_rtorrent(torrent_hash, waiting):
    from comicarr.app.downloads.torrent.clients import rtorrent

    try:
        info = rtorrent.send_or_check(torrent_hash, check=True)
    except Exception as e:
        return unreachable(e)
    if not info:
        return absent(torrent_hash)
    return _found(
        torrent_hash,
        name=info.get("name"),
        folder=info.get("folder"),
        completed=bool(info.get("completed")),
        files=info.get("files") or [],
        label=info.get("label"),
        total_filesize=info.get("total_filesize"),
        upload_total=info.get("upload_total"),
        download_total=info.get("download_total"),
        ratio=info.get("ratio"),
        time_started=info.get("time_started"),
        finished_waiting=_finished_among(waiting, info.get("listed") or [], lambda row: (row[0], row[1])),
    )


def _probe_deluge(torrent_hash, _waiting):
    from comicarr.app.downloads.torrent.clients import deluge

    client = deluge.TorrentClient()
    conn = normalize_connection_result(
        client.connect(
            runtime.current().config.DELUGE_HOST,
            runtime.current().config.DELUGE_USERNAME,
            runtime.current().config.DELUGE_PASSWORD,
        )
    )
    if isinstance(conn, dict) and conn.get("status") is False:
        return unreachable(conn.get("error", "deluge did not connect"))

    info = client.get_torrent(torrent_hash)
    if not info:
        try:
            client.conn.call("daemon.info")
        except Exception as e:
            return unreachable(e)
        return absent(torrent_hash)

    folder = info.get("save_path")
    files = [f.get("path") for f in (info.get("files") or []) if isinstance(f, dict)]
    return _found(
        torrent_hash,
        name=info.get("name"),
        folder=folder,
        completed=bool(info.get("is_finished")),
        files=[_join(folder, path) for path in files],
        label=info.get("label"),
        total_filesize=info.get("total_size"),
        upload_total=info.get("total_uploaded"),
        download_total=info.get("total_payload_download"),
        ratio=info.get("ratio"),
        time_started=info.get("time_added"),
    )


def _probe_qbittorrent(torrent_hash, waiting):
    from comicarr.app.downloads.torrent.clients import qbittorrent

    client = qbittorrent.TorrentClient()
    conn = normalize_connection_result(
        client.connect(
            runtime.current().config.QBITTORRENT_HOST,
            runtime.current().config.QBITTORRENT_USERNAME,
            runtime.current().config.QBITTORRENT_PASSWORD,
        )
    )
    if isinstance(conn, dict) and conn.get("status") is False:
        return unreachable(conn.get("error", "qbittorrent did not connect"))

    def entry_in(listing):
        return next((t for t in listing or [] if str(t.get("hash", "")).lower() == torrent_hash.lower()), None)

    listing, entry = [], None
    if waiting:
        try:
            listing = client.list_torrents("|".join([torrent_hash, *waiting]))
            entry = entry_in(listing)
        except Exception as e:
            logger.fdebug("[TORRENT-MONITOR] qbittorrent did not list the waiting torrents: %s" % e)
    if entry is None:
        try:
            entry = entry_in(client.list_torrents(torrent_hash))
        except Exception as e:
            return unreachable(e)
    if entry is None:
        return absent(torrent_hash)

    folder = entry.get("save_path") or entry.get("content_path")
    try:
        members = [member for member in client.torrent_files(torrent_hash) or [] if member.get("name")]
    except Exception:
        members = []

    result = _found(
        torrent_hash,
        name=entry.get("name"),
        folder=folder,
        completed=float(entry.get("progress") or 0) >= 1,
        files=[_join(folder, member["name"]) for member in members],
        label=entry.get("category"),
        total_filesize=entry.get("size"),
        upload_total=entry.get("uploaded"),
        download_total=entry.get("downloaded"),
        ratio=entry.get("ratio"),
        time_started=entry.get("added_on"),
        finished_waiting=_finished_among(waiting, listing, lambda t: (t["hash"], float(t["progress"]) >= 1)),
    )
    result["state"] = entry.get("state")
    result["last_activity"] = entry.get("last_activity")
    result["download_speed"] = entry.get("dlspeed")
    result["complete_files"] = [
        _join(folder, member["name"])
        for member in members
        if member.get("progress") == 1 and member.get("priority") != 0
    ]
    return result


def fail_over_stalled_qbittorrent(row, snapshot, *, now=None):
    """Fail over after the client reports an idle, started torrent past its deadline."""
    config = runtime.current().config
    minutes = getattr(config, "TORRENT_STALL_MINUTES", 0)
    if (
        not minutes
        or not getattr(config, "FAILED_AUTO", False)
        or snapshot.get("client") != "qbittorrent"
        or snapshot.get("completed")
        or snapshot.get("state") not in {"downloading", "stalledDL", "metaDL", "forcedDL", "forcedMetaDL"}
        or snapshot.get("download_speed")
        or not row
        or row.get("stage") != "snatched"
        or row.get("downloader_type") != "qbittorrent"
        or not row.get("hash")
    ):
        return False
    added = snapshot.get("time_started")
    active = snapshot.get("last_activity")
    if not isinstance(added, (int, float)) or added <= 0 or not isinstance(active, (int, float)):
        return False
    if (time.time() if now is None else now) - max(added, active) < minutes * 60:
        return False

    from comicarr.app.downloads.failed import retry_acquisition
    from comicarr.app.downloads.torrent.clients import qbittorrent

    if not retry_acquisition(row, "torrent_stalled"):
        return False
    client = qbittorrent.TorrentClient()
    connection = normalize_connection_result(
        client.connect(config.QBITTORRENT_HOST, config.QBITTORRENT_USERNAME, config.QBITTORRENT_PASSWORD)
    )
    if not (isinstance(connection, dict) and connection.get("status") is False):
        try:
            client.stop_torrent(row["hash"])
        except Exception as error:
            logger.warn("[TORRENT-MONITOR] Could not stop a retired qBittorrent job: %s", type(error).__name__)
    return True


def _probe_transmission(torrent_hash, waiting):
    from comicarr.app.downloads.torrent.clients import transmission

    client = transmission.TorrentClient()
    conn = normalize_connection_result(
        client.connect(
            runtime.current().config.TRANSMISSION_HOST,
            runtime.current().config.TRANSMISSION_USERNAME,
            runtime.current().config.TRANSMISSION_PASSWORD,
        )
    )
    if isinstance(conn, dict) and conn.get("status") is False:
        return unreachable(conn.get("error", "transmission did not connect"))

    listing, torrent = [], None
    if waiting:
        try:
            listing = client.list_progress([torrent_hash, *waiting])
            torrent = next((t for t in listing if t.hashString == torrent_hash), None)
        except Exception as e:
            logger.fdebug("[TORRENT-MONITOR] transmission did not list the waiting torrents: %s" % e)
    torrent = torrent or client.find_torrent(torrent_hash)
    if not torrent:
        return absent(torrent_hash)
    info = client.get_torrent(torrent)
    if not info:
        return absent(torrent_hash)
    return _found(
        torrent_hash,
        finished_waiting=_finished_among(waiting, listing, lambda t: (t.hashString, t.progress == 100)),
        **{k: info.get(k) for k in _TORRENT_FIELDS if k in info},
    )


def utorrent_base_url(host):
    """Normalise UTORRENT_HOST the way the uTorrent sender does.

    ``UTORRENT_HOST`` is documented as ``URL:PORT`` and may or may not carry a
    scheme or a trailing ``/gui``. The vendored client does
    ``urljoin(base_url, "token.html")`` and ``base_url + "?token="`` with no
    fix-up of its own, so an unnormalised host builds a URL that always fails.
    This mirrors comicarr/utorrent.py, which is the form known to work.
    """
    if not host:
        return host
    if not host.startswith("http"):
        host = "http://" + host
    if host.endswith("/"):
        host = host[:-1]
    if host.endswith("/gui"):
        host = host[:-4]
    return "%s/gui/" % host


def _probe_utorrent(torrent_hash, waiting):
    from comicarr.app.downloads.torrent.clients import utorrent

    client = utorrent.TorrentClient()
    conn = normalize_connection_result(
        client.connect(
            utorrent_base_url(runtime.current().config.UTORRENT_HOST),
            runtime.current().config.UTORRENT_USERNAME,
            runtime.current().config.UTORRENT_PASSWORD,
        )
    )
    if isinstance(conn, dict) and conn.get("status") is False:
        return unreachable(conn.get("error", "utorrent did not connect"))

    torrent = client.find_torrent(torrent_hash)
    if not torrent:
        return absent(torrent_hash)
    info = client.get_torrent(torrent)
    if not info:
        return absent(torrent_hash)
    return _found(
        torrent_hash,
        finished_waiting=_finished_among(waiting, client.listed, lambda row: (row[0], row[4] == 1000)),
        **{k: info.get(k) for k in _TORRENT_FIELDS if k in info},
    )


_PROBES = {
    "rtorrent": _probe_rtorrent,
    "deluge": _probe_deluge,
    "qbittorrent": _probe_qbittorrent,
    "transmission": _probe_transmission,
    "utorrent": _probe_utorrent,
}

PAUSABLE_ROUTES = frozenset({"deluge", "transmission", "utorrent"})


def _join(folder, path):
    if not path:
        return path
    if not folder or os.path.isabs(path):
        return path
    return os.path.join(folder, path)


QBITTORRENT_QUEUE = ".comicarr-qbittorrent"


def _completed_archives(snapshot):
    root = validate_mapped_path(snapshot.get("folder"))
    if not root.is_dir():
        raise PostProcessCommandError("qBittorrent's save path must be a directory")
    files = []
    for path in dict.fromkeys(map(Path, snapshot.get("complete_files") or ())):
        if path.suffix.casefold() not in COMIC_EXTENSIONS:
            continue
        if not path.is_relative_to(root) or path.resolve() != path or not path.is_file():
            raise PostProcessCommandError("A completed torrent archive is outside its save path or missing")
        files.append(path)
    if not files:
        raise PostProcessCommandError("The completed torrent contains no readable comic archives")

    return root, files


def qbittorrent_queue_folder(snapshot):
    """Keep an empty command anchor for restart recovery. Never process the save root."""
    root, _ = _completed_archives(snapshot)
    queue = root / QBITTORRENT_QUEUE
    queue.mkdir(mode=0o700, exist_ok=True)
    if queue.is_symlink() or any(queue.iterdir()):
        raise PostProcessCommandError("The qBittorrent queue directory must be empty and local")
    return str(queue)


@contextmanager
def stage_qbittorrent_download(torrent_hash, queue):
    """Only the claimed processor owns a writable copy, including on restart."""
    if not torrent_hash:
        raise PostProcessCommandError("Missing qBittorrent download identity")
    snapshot = probe(torrent_hash)
    if snapshot.get("client") != "qbittorrent" or not snapshot.get("completed"):
        raise PostProcessCommandError("The completed qBittorrent download is unavailable")
    root, files = _completed_archives(snapshot)
    if root / QBITTORRENT_QUEUE != Path(queue):
        raise PostProcessCommandError("The qBittorrent save path has changed")
    with tempfile.TemporaryDirectory(prefix=".comicarr-torrent-", dir=root) as staged:
        for path in files:
            destination = Path(staged) / path.relative_to(root)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
        yield staged


def _pause_credentials(route):
    """Return (client module, host, user, password) for a pausable route."""
    if route == "deluge":
        from comicarr.app.downloads.torrent.clients import deluge as module

        return (
            module,
            runtime.current().config.DELUGE_HOST,
            runtime.current().config.DELUGE_USERNAME,
            runtime.current().config.DELUGE_PASSWORD,
        )
    if route == "transmission":
        from comicarr.app.downloads.torrent.clients import transmission as module

        return (
            module,
            runtime.current().config.TRANSMISSION_HOST,
            runtime.current().config.TRANSMISSION_USERNAME,
            runtime.current().config.TRANSMISSION_PASSWORD,
        )
    if route == "utorrent":
        from comicarr.app.downloads.torrent.clients import utorrent as module

        return (
            module,
            utorrent_base_url(runtime.current().config.UTORRENT_HOST),
            runtime.current().config.UTORRENT_USERNAME,
            runtime.current().config.UTORRENT_PASSWORD,
        )
    return None


def _pausable_client():
    """Return ``(route, connected client)`` exposing start/stop, or ``(None, None)``."""
    route = configured_route()
    if route not in PAUSABLE_ROUTES:
        return None, None

    credentials = _pause_credentials(route)
    if credentials is None:
        logger.warn("[TORRENT-MONITOR] %s is pausable but has no client wiring" % route)
        return None, None

    module, host, user, password = credentials
    client = module.TorrentClient()
    conn = normalize_connection_result(client.connect(host, user, password))
    if isinstance(conn, dict) and conn.get("status") is False:
        logger.warn("[TORRENT-MONITOR] could not connect to %s to pause/resume" % route)
        return None, None
    return route, client


def _pause_target(route, client, torrent_hash):
    """Resolve what this client's start/stop expects for ``torrent_hash``.

    Deluge and uTorrent take the hash. Transmission's ``stop_torrent``/
    ``start_torrent`` call ``.stop()``/``.start()`` on a vendor torrent object,
    so the hash has to be resolved to a handle first.
    """
    if route != "transmission":
        return torrent_hash
    return client.find_torrent(torrent_hash)


def pause(torrent_hash):
    """Pause a torrent so its files can be copied. False when unsupported."""
    route, client = _pausable_client()
    if client is None:
        return False
    try:
        target = _pause_target(route, client, torrent_hash)
        if not target:
            logger.warn("[TORRENT-MONITOR] %s has no torrent %s to pause" % (route, torrent_hash))
            return False
        return client.stop_torrent(target) is not False
    except Exception as e:
        logger.warn("[TORRENT-MONITOR] could not pause %s: %s" % (torrent_hash, e))
        return False


def resume(torrent_hash):
    """Resume a torrent paused by :func:`pause`."""
    route, client = _pausable_client()
    if client is None:
        return False
    try:
        target = _pause_target(route, client, torrent_hash)
        if not target:
            logger.warn("[TORRENT-MONITOR] %s has no torrent %s to resume" % (route, torrent_hash))
            return False
        return client.start_torrent(target) is not False
    except Exception as e:
        logger.warn("[TORRENT-MONITOR] could not resume %s: %s" % (torrent_hash, e))
        return False


def probe(torrent_hash, waiting=()):
    """Return a normalised view of ``torrent_hash`` from the configured client.

    ``finished_waiting`` holds which of the ``waiting`` hashes (lower case) the
    client showed as finished in the same answer. Deluge's answer holds only
    ``torrent_hash``, so there it is always empty.

    Always returns a mapping carrying ``reachable`` and ``found``. Raises
    nothing: an adapter that throws is reported as unreachable, because a
    thrown exception cannot distinguish a dead client from a missing torrent.
    """
    route = configured_route()
    if route is None:
        return unreachable("no monitorable torrent client is configured")

    try:
        result = _PROBES[route](torrent_hash, waiting)
    except Exception as e:
        logger.warn("[TORRENT-MONITOR] %s probe failed for %s: %s" % (route, torrent_hash, e))
        return unreachable(e)

    result["client"] = route
    return result
