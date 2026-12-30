"""Join the two heads K-175 and K-180 left on main (K-181).

Revision ID: k181_merge_heads
Revises: k175_coverage, k180_vote_key_prefix
Create Date: 2026-11-28

K-175 and K-180 both followed k174_voting_seats and merged a minute apart, so main had two heads.
Merged migrations are never edited (AGENTS.md rule 23), so this revision follows both and changes
nothing in the schema.
"""

from sqlfile import run_sql_file

revision = "k181_merge_heads"
down_revision = ("k175_coverage", "k180_vote_key_prefix")
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
