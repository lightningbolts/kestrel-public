"""Same-day roll call order: the indexes and home read (K-860, decision 0770)."""

from sqlfile import run_sql_file

revision = "k860_vote_order_idx"
down_revision = "k860_vote_order"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
