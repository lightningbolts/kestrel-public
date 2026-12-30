"""Measure alert latency (K-870, decision 0778)."""

from sqlfile import run_sql_file

revision = "k870_latency_benchmarks"
down_revision = "k865_embed_matched_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
