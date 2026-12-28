#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Store ebook file fingerprints and catalogue metadata."""

from sqlalchemy import Column, String, Text, inspect

from alembic import op

revision = "0028_ebook_file_metadata"
down_revision = "0027_ebook_job_retries"
branch_labels = None
depends_on = None


def upgrade():
    schema = inspect(op.get_bind())
    present = {column["name"] for column in schema.get_columns("ebooks")}
    for name, kind in (
        ("file_sha256", String(64)),
        ("identity_key", String(64)),
        ("description", Text),
        ("language", String(64)),
        ("identifiers", Text),
    ):
        if name not in present:
            op.add_column("ebooks", Column(name, kind))
    indexes = {index["name"] for index in schema.get_indexes("ebooks")}
    if "ebooks_file_sha256" not in indexes:
        op.create_index("ebooks_file_sha256", "ebooks", ["file_sha256"], unique=True)
    if "ebooks_identity_key" not in indexes:
        op.create_index("ebooks_identity_key", "ebooks", ["identity_key"])


def downgrade():
    op.drop_index("ebooks_identity_key", table_name="ebooks")
    op.drop_index("ebooks_file_sha256", table_name="ebooks")
    with op.batch_alter_table("ebooks") as batch:
        for name in ("file_sha256", "identity_key", "description", "language", "identifiers"):
            batch.drop_column(name)
