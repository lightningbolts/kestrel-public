"""Washington fiscal notes from OFM (K-94).

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-25

One new core table, core.fiscal_note_packages: one row per OFM fiscal note package (one PDF),
written by the normalizer from the OFM search list. core.fiscal_notes gains the package, the
page, the agency code, the form, and the impact, and its key becomes the package and page: a
Partial and a Final package for one version can come out on the same day, and one package can
hold two notes from one agency. A freshness target for the daily read.
docs/decisions/0112-wa-fiscal-notes.md
"""

from sqlfile import run_sql_file

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
