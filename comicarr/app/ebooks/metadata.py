#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Open Library work discovery and edition metadata."""

import json
import re

import requests

from comicarr.app.common.series_names import identity_words

BASE = "https://openlibrary.org"
BOOK_ID = re.compile(r"(?:OL[0-9]+W|local-[a-f0-9]{26})")
WORK_ID = re.compile(r"OL[0-9]+W")
EDITION_ID = re.compile(r"OL[0-9]+M")


def author_forms(credit):
    """Known spellings, including catalog last-name-first credits."""
    name = tuple(identity_words(credit))
    if not name:
        return set()
    forms = {name}
    surname, comma, given = credit.partition(",")
    if comma and surname.strip() and given.strip():
        forms.add(tuple(identity_words(given)) + tuple(identity_words(surname)))
    elif len(name) > 1:
        forms.add(name[-1:] + name[:-1])
    return forms


def book_title_forms(book, edition):
    titles = [book["title"]] + ([edition["title"]] if edition else [])
    return {tuple(identity_words(title)) for title in titles if title}


def isbn13(value):
    code = re.sub(r"[\s-]", "", value).upper()
    if re.fullmatch(r"[0-9]{9}[0-9X]", code):
        digits = [int(c) for c in code[:9]] + [10 if code[-1] == "X" else int(code[-1])]
        if sum(digit * (10 - i) for i, digit in enumerate(digits)) % 11:
            return None
        stem = "978" + code[:9]
        return stem + str(-sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(stem)) % 10)
    if re.fullmatch(r"97[89][0-9]{10}", code):
        if sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(code)) % 10 == 0:
            return code
    return None


def _get(path, params=None):
    with requests.get(
        BASE + path,
        params=params,
        headers={"User-Agent": "Comicarr (https://github.com/comicarr/comicarr)"},
        timeout=(4, 8),
        stream=True,
    ) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_content(64 * 1024):
            data.extend(chunk)
            if len(data) > 1024 * 1024:
                raise requests.RequestException("Open Library response exceeds the size limit.")
    try:
        result = json.loads(data)
    except (ValueError, UnicodeError) as e:
        raise requests.RequestException("Open Library returned malformed metadata.") from e
    if not isinstance(result, dict):
        raise requests.RequestException("Open Library returned unexpected metadata.")
    return result


def author_names(doc):
    return _strings(doc.get("author_name"), 8)


def work_docs(params):
    docs = _get("/search.json", params).get("docs", [])
    if not isinstance(docs, list):
        raise requests.RequestException("Open Library returned unexpected search results.")
    return [doc for doc in docs[:50] if isinstance(doc, dict)]


def search(query, author=""):
    isbn = isbn13(query)
    params = {"limit": 25, "fields": "key,title,author_name,first_publish_year,cover_i,edition_key"}
    if isbn:
        raw_edition = _get(f"/isbn/{isbn}.json")
        edition = edition_record(raw_edition)
        if edition is None:
            raise requests.RequestException("Open Library returned an invalid ISBN edition.")
        work_key = raw_edition["works"][0]["key"]
        if not isinstance(work_key, str) or not re.fullmatch(r"/works/OL[0-9]+W", work_key):
            raise requests.RequestException("Open Library returned an invalid ISBN work identifier.")
        params["q"] = "key:" + work_key
    else:
        params["title" if author else "q"] = query
        if author:
            params["author"] = author
        edition = None
    return [
        {
            "id": doc["key"].rsplit("/", 1)[-1],
            "title": doc["title"],
            "authors": author_names(doc),
            "year": doc.get("first_publish_year"),
            "cover": f"https://covers.openlibrary.org/b/id/{doc['cover_i']}-M.jpg" if doc.get("cover_i") else None,
            "edition": edition,
        }
        for doc in work_docs(params)
        if isinstance(doc.get("key"), str)
        and WORK_ID.fullmatch(doc["key"].rsplit("/", 1)[-1])
        and isinstance(doc.get("title"), str)
        and doc["title"].strip()
    ]


def _strings(value, limit):
    if not isinstance(value, list):
        return []
    return [item.strip()[:250] for item in value[:limit] if isinstance(item, str) and item.strip()]


def edition_record(value):
    if not isinstance(value, dict):
        return None
    key, title = value.get("key"), value.get("title")
    if not isinstance(key, str) or not isinstance(title, str) or not title.strip():
        return None
    edition_id = key.rsplit("/", 1)[-1]
    if not EDITION_ID.fullmatch(edition_id) or len(edition_id) > 32:
        return None
    numbers = _strings(value.get("isbn_13"), 25) + _strings(value.get("isbn_10"), 25)
    published = value.get("publish_date")
    return {
        "id": edition_id,
        "title": title.strip()[:500],
        "isbn": next((isbn for code in numbers if (isbn := isbn13(code))), None),
        "publisher": ", ".join(_strings(value.get("publishers"), 8)) or None,
        "published": published.strip()[:100] if isinstance(published, str) and published.strip() else None,
    }


def editions(work_id):
    values = _get(f"/works/{work_id}/editions.json", {"limit": 50}).get("entries")
    if not isinstance(values, list):
        return []
    return [edition for value in values[:50] if (edition := edition_record(value))]


def linked_edition_document(work_id, edition_id):
    """Fetch an edition only when the catalog links it to the requested work."""
    if not WORK_ID.fullmatch(work_id) or not EDITION_ID.fullmatch(edition_id):
        raise ValueError("Invalid Open Library work or edition identifier.")
    value = _get(f"/books/{edition_id}.json")
    links = value.get("works")
    if not isinstance(links, list) or not any(
        isinstance(link, dict) and link.get("key") == f"/works/{work_id}" for link in links
    ):
        raise ValueError("The edition does not belong to this work.")
    return value


def lookup(work_id, edition_id=None):
    work = _get(f"/works/{work_id}.json")
    if not isinstance(work.get("title"), str) or not work["title"].strip():
        raise requests.RequestException("Open Library returned an invalid work title.")
    docs = work_docs({"q": f"key:/works/{work_id}", "fields": "key,author_name", "limit": 1})
    authors = next((author_names(doc) for doc in docs if doc.get("key") in (work_id, f"/works/{work_id}")), [])
    preferred = None
    if edition_id:
        value = linked_edition_document(work_id, edition_id)
        preferred = edition_record(value)
        if preferred is None or preferred["id"] != edition_id:
            raise requests.RequestException("Open Library returned invalid edition metadata.")
    return work["title"].strip()[:500], authors, preferred
