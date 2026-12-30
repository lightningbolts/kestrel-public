"""Store each statute link's ancestor cites, so a large part lists its bills by index (K-756).

Revision ID: k756_link_ancestors
Revises: k753_heavy_read_idx
Create Date: 2026-12-10

A structural node whose sections are not text-prefixed by its own cite (California's "Cal. Code"
over "Cal. Penal Code § 1", U.S. Code chapters, Illinois's "10 ILCS", Pennsylvania's titles) made
statuteBills walk every node under it on each request. California's root holds 161,750 nodes and
the page passed the web role's 2 s statement timeout. The loader now stores each link's ancestor
cites, and the page matches them by containment (decision 0720).
"""

from sqlfile import run_sql_file

revision = "k756_link_ancestors"
down_revision = "k753_heavy_read_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
