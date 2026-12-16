#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Open Library work discovery and edition metadata."""

import re
import unicodedata

import requests

BASE = "https://openlibrary.org"
WORK_ID = re.compile(r"OL[0-9]+W")
EDITION_ID = re.compile(r"OL[0-9]+M")


def words(value):
    plain = unicodedata.normalize("NFKD", value.casefold())
    return re.findall(r"[^\W_]+", "".join(c for c in plain if not unicodedata.combining(c)))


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
    response = requests.get(
        BASE + path,
        params=params,
        headers={"User-Agent": "Comicarr (https://github.com/comicarr/comicarr)"},
        timeout=12,
    )
    response.raise_for_status()
    return response.json()


def search(query, author=""):
    isbn = isbn13(query)
    params = {"limit": 25, "fields": "key,title,author_name,first_publish_year,cover_i,edition_key"}
    if isbn:
        edition = _get(f"/isbn/{isbn}.json")
        params["q"] = "key:" + edition["works"][0]["key"]
    else:
        params["title" if author else "q"] = query
        if author:
            params["author"] = author
        edition = None
    return [
        {
            "id": doc["key"].rsplit("/", 1)[-1],
            "title": doc["title"],
            "authors": doc.get("author_name", []),
            "year": doc.get("first_publish_year"),
            "cover": f"https://covers.openlibrary.org/b/id/{doc['cover_i']}-M.jpg" if doc.get("cover_i") else None,
            "edition": edition_record(edition) if edition else None,
        }
        for doc in _get("/search.json", params).get("docs", [])
        if WORK_ID.fullmatch(doc.get("key", "").rsplit("/", 1)[-1]) and doc.get("title")
    ]


def edition_record(value):
    isbns = value.get("isbn_13", []) + value.get("isbn_10", [])
    return {
        "id": value["key"].rsplit("/", 1)[-1],
        "title": value["title"],
        "isbn": next((isbn for code in isbns if (isbn := isbn13(code))), None),
        "publisher": ", ".join(value.get("publishers", [])) or None,
        "published": value.get("publish_date"),
    }


def editions(work_id):
    values = _get(f"/works/{work_id}/editions.json", {"limit": 50}).get("entries", [])
    return [edition_record(value) for value in values if value.get("key") and value.get("title")]


def lookup(work_id, edition_id=None):
    work = _get(f"/works/{work_id}.json")
    authors = []
    for value in work.get("authors", [])[:8]:
        key = value.get("author", {}).get("key", "")
        if re.fullmatch(r"/authors/OL[0-9]+A", key):
            author = _get(key + ".json").get("name")
            if author:
                authors.append(author)
    preferred = None
    if edition_id:
        value = _get(f"/books/{edition_id}.json")
        if {"key": f"/works/{work_id}"} not in value.get("works", []):
            raise ValueError("The edition does not belong to this work.")
        preferred = edition_record(value)
    return work["title"], authors, preferred


def contains(haystack, needle):
    return bool(needle and f" {' '.join(needle)} " in f" {' '.join(haystack)} ")
