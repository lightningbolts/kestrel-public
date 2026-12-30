"""Store one vector per bill and its ranked policy matches (K-857, decision 0765)."""

from sqlfile import run_sql_file

revision = "k857_policy_embeddings"
down_revision = "k833_live_read_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
