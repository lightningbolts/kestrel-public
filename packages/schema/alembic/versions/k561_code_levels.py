"""Statute codes at every level, their cross-references, and how many bills change each one
(K-561, decision 0602).

core.statute_nodes gains the levels the U.S. Code and state codes nest, a depth from the title,
and a section count for the tree map. core.statute_references holds the cites one stored section
names, and core.statute_activity rolls the bills that change a node up to its ancestors. The
normalizer is the only writer of all three.
"""

from sqlfile import run_sql_file

revision = "k561_code_levels"
down_revision = "k516_hearing_sources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
