#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Authenticated ebook discovery, requests, downloads and library management."""

import re
from contextlib import contextmanager
from typing import Annotated, Literal

import requests
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from starlette.responses import Response

from comicarr.app.core.file_response import ComicFileResponse
from comicarr.app.core.security import require_session
from comicarr.app.ebooks import acquisition, artwork, epub, files, metadata, service

router = APIRouter(prefix="/api/ebooks", tags=["ebooks"], dependencies=[Depends(require_session)])


class Settings(BaseModel):
    root: str = Field(max_length=4096)
    download_root: str = Field(max_length=4096)
    categories: str = Field(pattern=r"^\d+(,\d+)*$", max_length=128)
    descriptor_hosts: str | None = Field(default=None, max_length=4096)
    torrent_first: bool
    usenet: bool
    automatic: bool


class BookRequest(BaseModel):
    id: str = Field(pattern=r"^OL[0-9]+W$", max_length=32)
    edition_id: str | None = Field(default=None, pattern=r"^OL[0-9]+M$", max_length=32)
    monitored: bool = True
    wanted: bool = True


class LocalBookRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    authors: list[Annotated[str, Field(max_length=250)]] = Field(default_factory=list, max_length=32)
    isbn: str | None = Field(default=None, max_length=64)


class BookMetadataEdit(LocalBookRequest):
    language: str = Field(default="", max_length=64)
    description: str = Field(default="", max_length=10000)
    edition_title: str = Field(default="", max_length=500)
    publisher: str = Field(default="", max_length=500)
    published: str = Field(default="", max_length=100)


class BookFlags(BaseModel):
    monitored: bool | None = None
    wanted: bool | None = None


class Grab(BaseModel):
    release_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def _book(book_id):
    book = service.get_book(book_id) if metadata.BOOK_ID.fullmatch(book_id) else None
    if not book:
        raise HTTPException(404, "Ebook request not found.")
    return book


@contextmanager
def _edit(book_id):
    try:
        with service.book_operation(book_id):
            yield
    except service.BookBusy as e:
        raise HTTPException(409, str(e)) from e


def _provider(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code == 404:
            raise HTTPException(404, "Open Library could not find this book or edition.") from e
        raise HTTPException(502, "Open Library returned an error.") from e
    except (requests.RequestException, LookupError, TypeError) as e:
        raise HTTPException(502, "Open Library is unavailable or returned invalid metadata.") from e
    except acquisition.ProviderError as e:
        raise HTTPException(502, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/settings")
def get_settings():
    return service.settings()


@router.put("/settings")
def save_settings(payload: Settings):
    return _provider(service.configure, {**service.settings(), **payload.model_dump(exclude_none=True)})


@router.get("/search")
def search(
    q: Annotated[str, Query(min_length=1, max_length=250)],
    author: Annotated[str, Query(max_length=250)] = "",
):
    q = q.strip()
    if not q:
        raise HTTPException(422, "Enter a title, author or ISBN.")
    works = _provider(metadata.search, q, author.strip())
    existing = service.existing_requests([item["id"] for item in works])
    return [{**work, "in_library": work["id"] in existing} for work in works]


@router.get("/editions/{work_id}")
def list_editions(work_id: str):
    if not metadata.WORK_ID.fullmatch(work_id):
        raise HTTPException(404, "Open Library work not found.")
    return _provider(metadata.editions, work_id)


@router.get("")
def library(
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
    q: Annotated[str, Query(max_length=250)] = "",
    wanted: bool = False,
    available: bool = False,
    monitored: bool | None = None,
    downloading: bool = False,
    sort: Literal["title", "authors"] = "title",
    desc: bool = False,
):
    return service.library_page(
        offset,
        limit,
        query=q,
        wanted=wanted,
        available=available,
        monitored=monitored,
        downloading=downloading,
        sort=sort,
        desc=desc,
    )


@router.get("/{book_id}")
def book_detail(book_id: str):
    return service.detail(_book(book_id))


@router.post("", status_code=201)
def request_book(payload: BookRequest):
    return _provider(service.add, payload.id, payload.edition_id, payload.monitored, payload.wanted)


@router.post("/local", status_code=201)
def request_local(payload: LocalBookRequest):
    return _provider(service.add_local, payload.title, payload.authors, payload.isbn)


@router.put("/{book_id}/metadata")
def update_metadata(book_id: str, payload: BookMetadataEdit):
    with _edit(book_id):
        book = _book(book_id)
        if service.job(book_id):
            raise HTTPException(409, "Finish or clear the active download before editing book metadata.")
        return _provider(service.edit_metadata, book, payload.model_dump())


@router.delete("/{book_id}")
def remove_book(book_id: str):
    with _edit(book_id):
        book = _book(book_id)
        try:
            return _provider(service.remove, book)
        except OSError as e:
            raise HTTPException(409, "Could not preserve the EPUB in the removed-books folder.") from e


@router.get("/{book_id}/cover")
def get_cover(book_id: str):
    _book(book_id)
    row = service.cover(book_id)
    if row is None:
        raise HTTPException(404, "Ebook cover unavailable.")
    return Response(row["jpeg"], media_type="image/jpeg")


@router.put("/{book_id}/cover")
def upload_cover(book_id: str, file: Annotated[UploadFile, File()]):
    if file.size and file.size > artwork.MAX_SOURCE:
        raise HTTPException(413, "Cover image exceeds the size limit.")
    with _edit(book_id):
        return _provider(service.set_cover, _book(book_id), file.file.read(artwork.MAX_SOURCE + 1))


@router.delete("/{book_id}/cover")
def restore_cover(book_id: str):
    with _edit(book_id):
        return _provider(service.set_cover, _book(book_id))


@router.patch("/{book_id}")
def update_book(book_id: str, payload: BookFlags):
    with _edit(book_id):
        book = _book(book_id)
        changes = payload.model_dump(exclude_none=True)
        if changes.get("wanted"):
            if service.library_file(book):
                raise HTTPException(409, "This book already has an EPUB.")
            changes.update(checked_at=None, imported_at=None, file_sha256=None)
        if changes:
            service.change(book_id, **changes)
        return service.detail(_book(book_id))


@router.get("/{book_id}/releases")
def release_search(book_id: str):
    return [
        {key: value for key, value in item.items() if key != "link"}
        for item in _provider(acquisition.releases, _book(book_id))
    ]


@router.post("/{book_id}/grab")
def grab(book_id: str, payload: Grab):
    return _provider(acquisition.grab, _book(book_id), payload.release_id)


@router.post("/{book_id}/check")
def check_download(book_id: str):
    _book(book_id)
    _provider(acquisition.reconcile, book_id, force=True)
    return service.detail(_book(book_id))


@router.delete("/{book_id}/download")
def clear_download(book_id: str):
    with _edit(book_id):
        _book(book_id)
        service.clear_job(book_id, "Download tracking cleared. The client job was left in place.")
        return service.detail(_book(book_id))


def _accept_epub(file):
    if not file.filename or not re.search(r"\.epub$", file.filename, re.I):
        raise HTTPException(415, "Choose an EPUB file.")
    if file.size and file.size > epub.MAX_BYTES:
        raise HTTPException(413, "EPUB exceeds the size limit.")


@router.post("/files/preview")
def preview_epub(file: Annotated[UploadFile, File()]):
    _accept_epub(file)
    try:
        return _provider(files.preview, file.file)
    except OSError as e:
        raise HTTPException(409, "Could not read the file or access the ebook library directory.") from e


@router.post("/files/import")
def import_epub(
    file: Annotated[UploadFile, File()],
    sha256: Annotated[str, Form(pattern=r"^[a-f0-9]{64}$")],
    book_id: Annotated[str | None, Form(pattern=r"^(?:OL[0-9]+W|local-[a-f0-9]{26})$")] = None,
    separate: Annotated[bool, Form()] = False,
):
    _accept_epub(file)
    if book_id and separate:
        raise HTTPException(422, "Choose an existing book or import as a separate book.")
    try:
        return _provider(files.adopt, file.file, sha256, target_id=book_id, separate=separate)
    except OSError as e:
        raise HTTPException(409, "Could not write to the ebook library directory.") from e


@router.post("/{book_id}/import")
def upload_epub(book_id: str, file: Annotated[UploadFile, File()]):
    _accept_epub(file)
    try:
        return service.import_stream(_book(book_id), file.file)
    except service.BookBusy as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except OSError as e:
        raise HTTPException(409, "Could not write to the ebook library directory.") from e


@router.api_route("/{book_id}/file", methods=["GET", "HEAD"])
def download(book_id: str):
    book = _book(book_id)
    path = service.library_file(book)
    if path is None:
        raise HTTPException(404, "The EPUB is unavailable.")
    return ComicFileResponse(path, media_type=epub.MIME, filename=service.attachment_name(book))
