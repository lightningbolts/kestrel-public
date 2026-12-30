"""Same-day roll call order: the column (K-860, decision 0770)."""

from sqlfile import run_sql_file

revision = "k860_vote_order"
down_revision = "k856_policy_direction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
