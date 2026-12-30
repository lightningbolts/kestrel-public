"""Fiscal notes from more than one source (K-224, decision 0301).

Revision ID: k224_fiscal_sources
Revises: k225_legislator_links
Create Date: 2026-11-28

core.fiscal_note_packages holds notes from every legislature's own fiscal office, not only
OFM: each row names its source and the source's own key for the note, rows from sources other
than OFM take ids from a sequence that starts far above OFM's packageIds, a note can be
`published` (a source with no partial and final stages) and `link_only` (a note we link to but
do not parse), and a source that prints no date leaves `published_on` empty.
"""

from sqlfile import run_sql_file

revision = "k224_fiscal_sources"
down_revision = "k225_legislator_links"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
