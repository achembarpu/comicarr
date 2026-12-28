#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

"""Convert bounded embedded or uploaded covers to reader-compatible JPEGs."""

from io import BytesIO
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageOps

MAX_SOURCE = 6 * 1024 * 1024
MAX_JPEG = 60_000


def jpeg(data):
    if not data or len(data) > MAX_SOURCE:
        raise ValueError("Choose a cover image up to 6 MiB.")
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP", "GIF")) as source:
            if source.width * source.height > 12_000_000:
                raise ValueError("Cover image dimensions are too large.")
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((480, 720))
            for quality in (84, 70, 56, 42):
                result = BytesIO()
                image.save(result, "JPEG", quality=quality, optimize=True)
                if result.tell() <= MAX_JPEG:
                    return result.getvalue()
    except (OSError, Image.DecompressionBombError) as e:
        raise ValueError("Choose a readable JPEG, PNG, GIF or WebP cover.") from e
    raise ValueError("The cover could not be reduced to the supported size.")


def from_epub(path, member):
    if not member:
        return None
    try:
        with ZipFile(path) as archive:
            if archive.getinfo(member).file_size > MAX_SOURCE:
                return None
            return jpeg(archive.read(member))
    except (ValueError, KeyError, OSError, BadZipFile):
        return None
