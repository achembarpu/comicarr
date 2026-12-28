#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Store ebook settings, works, edition preferences and active acquisitions."""

from sqlalchemy import Column, Integer, String, Text, inspect

from alembic import op

revision = "0026_ebooks"
down_revision = "0025_storyarcs_empty_rows"
branch_labels = None
depends_on = None


def upgrade():
    present = set(inspect(op.get_bind()).get_table_names())
    if "ebook_settings" not in present:
        op.create_table(
            "ebook_settings",
            Column("id", Integer, primary_key=True),
            Column("root", Text, nullable=False),
            Column("download_root", Text, nullable=False),
            Column("categories", String(128), nullable=False),
            Column("torrent_first", Integer, nullable=False),
            Column("usenet", Integer, nullable=False),
            Column("automatic", Integer, nullable=False),
        )

    if "ebooks" not in present:
        op.create_table(
            "ebooks",
            Column("id", String(32), primary_key=True),
            Column("title", Text, nullable=False),
            Column("authors", Text, nullable=False),
            Column("monitored", Integer, nullable=False),
            Column("wanted", Integer, nullable=False),
            Column("checked_at", String(32)),
            Column("imported_at", String(32)),
            Column("message", Text),
        )

    if "ebook_editions" not in present:
        op.create_table(
            "ebook_editions",
            Column("book_id", String(32), primary_key=True),
            Column("id", String(32), nullable=False),
            Column("title", Text, nullable=False),
            Column("isbn", String(13)),
            Column("publisher", Text),
            Column("published", Text),
        )

    if "ebook_jobs" not in present:
        op.create_table(
            "ebook_jobs",
            Column("book_id", String(32), primary_key=True),
            Column("token", String(32), nullable=False),
            Column("protocol", String(16), nullable=False),
            Column("title", Text, nullable=False),
            Column("client_id", String(128)),
        )


def downgrade():
    for name in ("ebook_jobs", "ebook_editions", "ebooks", "ebook_settings"):
        op.drop_table(name)
