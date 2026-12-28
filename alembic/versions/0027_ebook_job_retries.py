#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

"""Persist ebook job retry deadlines and missing-client observations."""

from sqlalchemy import Column, String, inspect, text

from alembic import op

revision = "0027_ebook_job_retries"
down_revision = "0026_ebooks"
branch_labels = None
depends_on = None


def upgrade():
    schema = inspect(op.get_bind())
    columns = {column["name"] for column in schema.get_columns("ebook_jobs")}
    if "next_check_at" not in columns:
        op.add_column("ebook_jobs", Column("next_check_at", String(32)))
        op.execute(text("UPDATE ebook_jobs SET next_check_at = '1970-01-01T00:00:00+00:00'"))
    if "missing_since" not in columns:
        op.add_column("ebook_jobs", Column("missing_since", String(32)))
    if "ebook_jobs_due" not in {index["name"] for index in schema.get_indexes("ebook_jobs")}:
        op.create_index("ebook_jobs_due", "ebook_jobs", ["next_check_at", "book_id"])


def downgrade():
    op.drop_index("ebook_jobs_due", table_name="ebook_jobs")
    with op.batch_alter_table("ebook_jobs") as batch:
        batch.drop_column("missing_since")
        batch.drop_column("next_check_at")
