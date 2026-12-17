#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

"""Open Library discovery for single comic albums and collected editions."""

from datetime import datetime, timezone

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from comicarr.app.common.configured import issuedigits
from comicarr.app.common.series_kind import openlibrary_comic_id
from comicarr.app.common.series_names import dynamic_series_key, series_titles_match
from comicarr.app.core import db
from comicarr.app.core.tables import comics, issues
from comicarr.app.ebooks import metadata
from comicarr.app.series import location

_FIELDS = (
    "key,title,author_name,first_publish_year,subject_key,cover_i,"
    "editions,editions.key,editions.title,editions.language"
)
_GRAPHIC_SUBJECTS = {
    "bandes_dessinées",
    "cartoons_and_comics",
    "comic_books_strips",
    "comic_books_strips_etc.",
    "comics__graphic_novels",
    "comics__graphic_novels_general",
    "graphic_novels",
    "humor_form_comic_strips__cartoons",
}


def _query(query):
    return metadata.work_docs({"q": query + " AND language:eng", "fields": _FIELDS, "lang": "en", "limit": 50})


def _comic_record(doc):
    subjects = doc.get("subject_key")
    if not isinstance(subjects, list) or not any(isinstance(s, str) and s in _GRAPHIC_SUBJECTS for s in subjects):
        return None
    work = str(doc.get("key") or "").rsplit("/", 1)[-1]
    if not metadata.WORK_ID.fullmatch(work):
        return None
    editions = doc.get("editions") or {}
    if not isinstance(editions, dict):
        return None
    entries = editions.get("docs") or []
    if not isinstance(entries, list):
        return None
    for value in entries:
        languages = value.get("language") if isinstance(value, dict) else None
        if not isinstance(languages, list) or "eng" not in languages:
            continue
        edition = str(value.get("key") or "").rsplit("/", 1)[-1]
        title = value.get("title")
        if not metadata.EDITION_ID.fullmatch(edition) or not isinstance(title, str) or not title.strip():
            continue
        cover = doc.get("cover_i")
        year = doc.get("first_publish_year")
        return {
            "comicid": f"olc-{work}-{edition}",
            "name": title.strip()[:500],
            "authors": metadata.author_names(doc),
            "comicyear": str(year) if isinstance(year, int) and 1000 <= year <= 9999 else "0000",
            "publisher": "",
            "issues": "1",
            "comicimage": f"https://covers.openlibrary.org/b/id/{cover}-M.jpg" if isinstance(cover, int) else None,
            "metadata_source": "openlibrary",
            "content_type": "comic",
            "type": "One-Shot",
            "url": f"https://openlibrary.org/books/{edition}",
            "external_id": work,
        }
    return None


def search(title, *, limit, offset, sort=None):
    """Return bounded English graphic-book metadata without returning prose works."""
    query = title.strip()[:200].replace(chr(92), chr(92) * 2).replace('"', chr(92) + '"')
    results = [record for doc in _query(f'title:"{query}"') if (record := _comic_record(doc))]
    if sort in ("start_year:asc", "start_year:desc"):
        results.sort(key=lambda result: result["comicyear"], reverse=sort.endswith(":desc"))
    elif sort in ("name:asc", "name:desc"):
        results.sort(key=lambda result: result["name"].casefold(), reverse=sort.endswith(":desc"))
    else:
        results.sort(key=lambda result: not series_titles_match(result["name"], title))
    ids = {result["comicid"] for result in results}
    owned = set()
    if ids:
        owned = {row["ComicID"] for row in db.select_all(select(comics.c.ComicID).where(comics.c.ComicID.in_(ids)))}
    page = results[offset : offset + limit]
    return {
        "results": [dict(row, in_library=row["comicid"] in owned) for row in page],
        "pagination": {"total": len(results), "limit": limit, "offset": offset, "returned": len(page)},
    }


def _lookup_record(comic_id):
    work, edition = openlibrary_comic_id(comic_id).groups()
    doc = next((doc for doc in _query(f"key:/works/{work}") if doc.get("key") in (work, f"/works/{work}")), None)
    if not doc:
        return None
    try:
        selected = metadata.linked_edition_document(work, edition)
    except ValueError:
        return None
    languages = selected.get("languages") or []
    if not isinstance(languages, list) or not any(
        isinstance(language, dict) and language.get("key") == "/languages/eng" for language in languages
    ):
        return None
    choices = {"docs": [{"key": f"/books/{edition}", "title": selected.get("title"), "language": ["eng"]}]}
    record = _comic_record(dict(doc, editions=choices))
    if record:
        details = metadata.edition_record(selected) or {}
        record["publisher"] = details.get("publisher") or ""
    return record


def add(ctx, comic_id, folder, *, want):
    record = _lookup_record(comic_id)
    if record is None:
        return {"success": False, "status": 404, "error": "The English comic edition is no longer available."}
    if db.select_one(select(comics.c.ComicID).where(comics.c.ComicID == comic_id)):
        return {"success": True, "comicid": comic_id}
    try:
        folder = location.folder_for_new_series(comic_id, folder, ctx.config)
    except location.SeriesLocationError as error:
        return {"success": False, "status": error.status, "error": error.detail}
    title = record["name"]
    timestamp = datetime.now(timezone.utc).isoformat()
    issue_id = f"{comic_id}-1"
    values = {
        "ComicID": comic_id,
        "ComicName": title,
        "ComicSortName": title,
        "ComicYear": record["comicyear"],
        "ComicPublisher": record["publisher"],
        "Description": ", ".join(record["authors"]),
        "DynamicComicName": dynamic_series_key(title),
        "ComicImage": record["comicimage"],
        "ComicImageURL": record["comicimage"],
        "DetailURL": record["url"],
        "DateAdded": timestamp,
        "LastUpdated": timestamp,
        "Status": "Active",
        "Type": "One-Shot",
        "Have": 0,
        "Total": 1,
        "LatestIssue": "1",
        "LatestIssueID": issue_id,
        "intLatestIssue": issuedigits("1"),
        "ContentType": "comic",
        "MetadataSource": "openlibrary",
        "ExternalID": record["external_id"],
    }
    folder = folder or location.default_series_location(values)
    if not folder:
        return {"success": False, "status": 422, "error": "Set a comic library folder in Settings first."}
    values["ComicLocation"] = folder
    try:
        with db.get_engine().begin() as conn:
            conn.execute(insert(comics).values(**values))
            conn.execute(
                insert(issues).values(
                    IssueID=issue_id,
                    ComicID=comic_id,
                    ComicName=title,
                    IssueName=title,
                    Issue_Number="1",
                    Int_IssueNumber=issuedigits("1"),
                    DateAdded=timestamp,
                    Status="Wanted" if want else "Skipped",
                    AcquisitionIntent="wanted" if want else None,
                )
            )
    except IntegrityError:
        if not db.select_one(select(comics.c.ComicID).where(comics.c.ComicID == comic_id)):
            raise
    return {"success": True, "comicid": comic_id}


def refresh(comic_id):
    """Refresh descriptive metadata while preserving the edition and local library state."""
    record = _lookup_record(comic_id)
    if record is None:
        return {"success": False, "error": "The Open Library edition is no longer available."}
    with db.get_engine().begin() as conn:
        conn.execute(
            update(comics)
            .where(comics.c.ComicID == comic_id)
            .values(
                ComicPublisher=record["publisher"],
                Description=", ".join(record["authors"]),
                ComicImage=record["comicimage"],
                ComicImageURL=record["comicimage"],
                DetailURL=record["url"],
                LastUpdated=datetime.now(timezone.utc).isoformat(),
            )
        )
    return {"success": True, "message": "Open Library comic metadata refreshed"}
