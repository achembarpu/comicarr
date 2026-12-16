#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.


"""Store ebook cover artwork and trusted descriptor delivery hosts."""

from sqlalchemy import Column, Integer, LargeBinary, String, Text, inspect

from alembic import op

revision = "0029_ebook_management"
down_revision = "0028_ebook_file_metadata"
branch_labels = None
depends_on = None


def upgrade():
    schema = inspect(op.get_bind())
    if "descriptor_hosts" not in {column["name"] for column in schema.get_columns("ebook_settings")}:
        op.add_column("ebook_settings", Column("descriptor_hosts", Text))
    if "ebook_covers" not in set(schema.get_table_names()):
        op.create_table(
            "ebook_covers",
            Column("book_id", String(32), primary_key=True),
            Column("jpeg", LargeBinary, nullable=False),
            Column("custom", Integer, nullable=False),
        )


def downgrade():
    op.drop_table("ebook_covers")
    with op.batch_alter_table("ebook_settings") as batch:
        batch.drop_column("descriptor_hosts")
