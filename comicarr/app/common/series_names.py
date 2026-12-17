#  Copyright (C) 2025-2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Comicarr is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Comicarr.  If not, see <http://www.gnu.org/licenses/>.

"""Normalize series names into the key Comicarr matches folders and pull lists by."""

import re
import unicodedata

DYNAMIC_HANDLERS = [
    "/",
    "-",
    ":",
    ";",
    "'",
    '"',
    ",",
    "&",
    "?",
    "!",
    "+",
    "*",
    "(",
    ")",
    "\\u2014",
    "\\u2013",
    "\\u2019",
]
DYNAMIC_REPLACEMENTS = ["and", "the"]


def dynamic_series_name(series_name):
    """``series_name`` with punctuation and "and"/"the" marked as ``|`` wildcards.

    Moved unchanged from ``FileChecker.dynamic_replace`` (#1416).
    """
    series_name = re.sub(r"[\u2014|\u2013|\u2e3a|\u2e3b]", " - ", series_name)
    series_name = re.sub("\u2019", " ' ", series_name)
    seriesdynamic_handlers_match = [x for x in DYNAMIC_HANDLERS if x.lower() in series_name.lower()]
    seriesdynamic_replacements_match = [x for x in DYNAMIC_REPLACEMENTS if x.lower() in series_name.lower()]
    mod_seriesname = re.sub(r"[\s\s+\_\.]", "%$", series_name)
    mod_seriesname = re.sub(r"[\#]", "", mod_seriesname)
    ser_find = []
    sdrm_find = []
    if any([seriesdynamic_handlers_match, seriesdynamic_replacements_match]):
        for sdhm in seriesdynamic_handlers_match:
            ser_find.extend([m.start() for m in re.finditer("\\" + sdhm, mod_seriesname)])
            if len(ser_find) > 0:
                for sf in ser_find:
                    spacer = ""
                    for _i in range(0, len(sdhm)):
                        spacer += "|"
                    mod_seriesname = mod_seriesname[:sf] + spacer + mod_seriesname[sf + 1 :]

        for sdrm in seriesdynamic_replacements_match:
            sdrm_find.extend([m.start() for m in re.finditer(sdrm.lower(), mod_seriesname.lower())])
            if len(sdrm_find) > 0:
                for sd in sdrm_find:
                    spacer = ""
                    for _i in range(0, len(sdrm)):
                        spacer += "|"
                    mod_seriesname = mod_seriesname[:sd] + spacer + mod_seriesname[sd + len(sdrm) :]

    mod_seriesname = re.sub(r"\|+", "|", mod_seriesname)
    if mod_seriesname.endswith("|"):
        mod_seriesname = mod_seriesname[:-1]
    return re.sub(r"[\%\$]+", "", mod_seriesname)


def dynamic_series_key(series_name):
    """The ``DynamicComicName`` lookup key post-processing matches files against.

    Post-processing runs a filename's series through :func:`dynamic_series_name`
    and drops spaces and ``|`` before comparing it with this column, so every
    writer must store it the same way.
    """
    return re.sub(r"[\|\s]", "", dynamic_series_name(series_name).lower()).strip()


def identity_words(value):
    """Case- and accent-folded Unicode words with punctuation as boundaries."""
    plain = unicodedata.normalize("NFKD", value.casefold())
    return re.findall(r"[^\W_]+", "".join(char for char in plain if not unicodedata.combining(char)))


def series_title_key(title):
    """Canonical series tokens, preserving the words that distinguish titles."""
    words = identity_words(title.replace("×", " x ").replace("&", " and ").replace("’", "").replace("'", ""))
    return words[1:] if len(words) > 1 and words[0] == "the" else words


def series_titles_match(release_title, series_title, *, creator=None):
    """Compare complete titles or a title followed by a corroborated creator byline."""
    expected = series_title_key(series_title)
    if not expected:
        return False
    if series_title_key(release_title) == expected:
        return True
    if not creator:
        return False
    title, separator, byline = re.sub(r"\s[–—]\s", " - ", release_title).partition(" - ")
    if not separator or series_title_key(title) != expected:
        return False
    known_creator = identity_words(creator)
    credited = byline.casefold().replace("×", " x ").split(" x ")
    return (
        len(known_creator) >= 2
        and len(credited) >= 2
        and all(re.fullmatch(r"[^\W\d_]+(?: [^\W\d_]+)*", name) for name in credited)
        and any(identity_words(name) in (known_creator[:1], known_creator[-1:], known_creator) for name in credited)
    )
