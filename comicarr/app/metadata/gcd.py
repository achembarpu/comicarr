#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

"""Read-only, anonymous Grand Comics Database catalog access."""

import json
import re
import time
from datetime import date
from functools import lru_cache
from urllib.parse import urlsplit

import requests
from sqlalchemy import select

from comicarr.app.common.series_names import series_title_key
from comicarr.app.core import db
from comicarr.app.core.tables import comics

HOST = "www.comics.org"
BASE = f"https://{HOST}/api/v2"
PAGE_SIZE = 200
MAX_ISSUE_PAGES = 10
_cooldown_until = 0


@lru_cache(maxsize=64)
def _get(url, params, cache_window):
    del cache_window  # Bounded cache lifetime, never sent upstream.
    global _cooldown_until
    if time.monotonic() < _cooldown_until:
        raise requests.RequestException("Grand Comics Database anonymous rate limit is active.")
    with requests.get(
        url,
        params=dict(params),
        headers={
            "Accept": "application/json",
            "User-Agent": "Comicarr (https://github.com/frankieramirez/comicarr)",
        },
        timeout=(4, 8),
        stream=True,
        allow_redirects=False,
    ) as response:
        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After", "")
            wait = int(retry_after) if retry_after.isdecimal() and len(retry_after) <= 6 else 3600
            _cooldown_until = time.monotonic() + max(60, wait)
        response.raise_for_status()
        if response.status_code != 200:
            raise requests.RequestException("Unexpected Grand Comics Database status.")
        data = bytearray()
        for chunk in response.iter_content(64 * 1024):
            data.extend(chunk)
            if len(data) > 2 * 1024 * 1024:
                raise requests.RequestException("Grand Comics Database response exceeds the size limit.")
    try:
        payload = json.loads(data)
    except (ValueError, UnicodeError) as error:
        raise requests.RequestException("Grand Comics Database returned malformed metadata.") from error
    if not isinstance(payload, dict):
        raise requests.RequestException("Grand Comics Database returned an unexpected response.")
    return payload


def _fetch(path, **params):
    return _get(BASE + path, tuple(params.items()), int(time.monotonic() // 300))


def _positive_id(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _series_record(row):
    if not isinstance(row, dict):
        return None
    series_id, name, year = row.get("id"), row.get("name"), row.get("year_began")
    if not _positive_id(series_id) or not isinstance(name, str) or not name.strip():
        return None
    publisher = row.get("publisher")
    count = row.get("issue_count")
    return {
        "comicid": f"gcd-{series_id}",
        "name": name.strip()[:500],
        "comicyear": str(year) if _positive_id(year) and 1000 <= year <= 9999 else "0000",
        "publisher": str(publisher.get("name") or "")[:250] if isinstance(publisher, dict) else "",
        "issues": str(count) if _positive_id(count) else "0",
        "metadata_source": "gcd",
        "content_type": "comic",
        "url": f"https://{HOST}/series/{series_id}/",
        "external_id": str(series_id),
    }


def _rows(page):
    items = page.get("results")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items) or len(items) > PAGE_SIZE:
        raise requests.RequestException("Grand Comics Database returned an invalid catalog page.")
    return items


def _with_library(records):
    ids = {record["comicid"] for record in records}
    existing = (
        {row["ComicID"] for row in db.select_all(select(comics.c.ComicID).where(comics.c.ComicID.in_(ids)))}
        if ids
        else set()
    )
    return [dict(record, in_library=record["comicid"] in existing) for record in records]


def search(title, *, limit, offset, sort=None):
    """Offer numbered-run candidates before falling back to graphic-book editions."""
    page = _fetch("/series/", name=title.strip()[:200], language="en", page_size=PAGE_SIZE)
    records = [record for row in _rows(page) if (record := _series_record(row)) and int(record["issues"]) > 1]
    if sort in ("start_year:asc", "start_year:desc"):
        records.sort(key=lambda result: result["comicyear"], reverse=sort.endswith(":desc"))
    elif sort in ("count_of_issues:asc", "count_of_issues:desc"):
        records.sort(key=lambda result: int(result["issues"]), reverse=sort.endswith(":desc"))
    elif sort in ("name:asc", "name:desc"):
        records.sort(key=lambda result: result["name"].casefold(), reverse=sort.endswith(":desc"))
    else:
        query = series_title_key(title)
        records.sort(key=lambda result: (series_title_key(result["name"]) != query, result["comicyear"]))
    found = _with_library(records[offset : offset + limit])
    return {
        "results": found,
        "pagination": {"total": len(records), "limit": limit, "offset": offset, "returned": len(found)},
    }


def _series(series_id):
    row = _fetch(f"/series/{series_id}/")
    record = _series_record(row)
    if not record or record["external_id"] != series_id:
        raise requests.RequestException("Grand Comics Database returned a different series.")
    return row, record


def lookup(series_id):
    try:
        _row, record = _series(series_id)
    except requests.HTTPError as error:
        if error.response is not None and error.response.status_code == 404:
            return {"results": []}
        raise
    return {"results": _with_library([record])}


def _issue_pages(series_id):
    page = _fetch("/issues/", series=series_id, variant_of="false", page_size=PAGE_SIZE)
    seen = set()
    count = page.get("count")
    returned = 0
    for page_number in range(MAX_ISSUE_PAGES):
        rows = _rows(page)
        if not _positive_id(count) or page.get("count") != count:
            break
        returned += len(rows)
        yield from rows
        next_url = page.get("next")
        if next_url is None and returned == count:
            return
        if not isinstance(next_url, str) or next_url in seen or page_number == MAX_ISSUE_PAGES - 1:
            break
        parsed = urlsplit(next_url)
        if parsed.scheme != "https" or parsed.netloc != HOST or parsed.path != "/api/v2/issues/" or parsed.fragment:
            break
        seen.add(next_url)
        page = _get(next_url, (), int(time.monotonic() // 300))
    raise requests.RequestException("Grand Comics Database issue roster could not be read completely.")


def _date(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return None


_REPRINT = re.compile(r"\s*[\[(](?:[0-9]+(?:st|nd|rd|th)\s+printing|reprint)[\])]\s*$", re.I)


def metadata(series_id):
    """Return one row per original issue, keeping the provider's stable identities."""
    row, record = _series(series_id)
    expected_ids = row.get("active_issue_ids")
    if not isinstance(expected_ids, list) or not expected_ids or not all(map(_positive_id, expected_ids)):
        raise ValueError("Grand Comics Database does not list the issues for this series.")
    expected = set(expected_ids)
    seen = set()
    issues = []
    numbers = set()
    reprints = set()
    for issue in _issue_pages(series_id):
        owner = issue.get("series")
        issue_id = issue.get("id")
        if (
            not isinstance(owner, dict)
            or str(owner.get("id")) != series_id
            or not _positive_id(issue_id)
            or issue_id not in expected
            or issue_id in seen
        ):
            raise ValueError("Grand Comics Database returned an inconsistent issue roster.")
        seen.add(issue_id)
        if issue.get("variant_of") is not None:
            continue
        number = issue.get("number")
        if not isinstance(number, str) or not number.strip() or len(number) > 32:
            raise ValueError("Grand Comics Database has an issue without a usable number.")
        number = number.strip()
        original = _REPRINT.sub("", number)
        if original != number:
            reprints.add(str(int(original)) if re.fullmatch(r"[0-9]+", original) else original)
            continue
        if re.fullmatch(r"[0-9]+", number):
            number = str(int(number))
        if number in numbers:
            raise ValueError("Grand Comics Database returned ambiguous issue numbering.")
        numbers.add(number)
        title = issue.get("title")
        issues.append(
            {
                "IssueID": f"gcd-{issue_id}",
                "Issue_Number": number,
                "IssueName": title.strip()[:500] if isinstance(title, str) and title.strip() else None,
                "IssueDate": _date(issue.get("key_date")),
                "ReleaseDate": _date(issue.get("on_sale_date")),
            }
        )
    # The detail lists variants as well. Validate the complete unfiltered-original
    # page count at the transport boundary; the original-only result can be shorter.
    if not issues or not reprints.issubset(numbers) or record["comicyear"] == "0000":
        raise ValueError("Grand Comics Database could not confirm the numbered run.")
    return {
        "ComicName": record["name"],
        "ComicYear": record["comicyear"],
        "ComicPublisher": record["publisher"],
        "ComicVersion": None,
        "PublisherImprint": None,
        "Type": "Print" if len(issues) > 1 else "One-Shot",
        "ContentType": "comic",
        "MetadataSource": "gcd",
        "ExternalID": series_id,
        "DetailURL": record["url"],
    }, issues
