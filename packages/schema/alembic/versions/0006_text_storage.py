"""Compact storage for bill text: one line map per version, lz4 on large text (decision 0050).

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-22

core.bill_version_lines held one row per printed line, about 125 bytes each with its key, or
about 40 KB per version. The new core.bill_version_line_maps holds one row per version with the
same four values as compressed arrays, and core.bill_version_lines becomes a view over it with
the same columns, so readers do not change. Section bodies and diff hunks switch to lz4.
docs/decisions/0050-text-storage.md
"""

from sqlfile import run_sql_file

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
