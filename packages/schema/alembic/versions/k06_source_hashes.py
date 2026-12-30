"""Each source's own content hash for a bill (K-06, spec section 5, two sources for one state).

Revision ID: k06_source_hashes
Revises: k11_public_dashboards
Create Date: 2026-11-20

Washington has two sources (the fast adapter and the Open States scrapers). Each compares its
snapshot with the hash it last wrote, so a run of one never makes the other rewrite the bill
(AGENTS.md rule 4). docs/decisions/0014-k06-openstates-runner.md.
"""

from sqlfile import run_sql_file

revision = "k06_source_hashes"
down_revision = "k11_public_dashboards"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
