"""Track when each bill's embedding was last matched (K-865, decision 0775)."""

from sqlfile import run_sql_file

revision = "k865_embed_matched_at"
down_revision = "k860_vote_order_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
