from sqlfile import run_sql_file

revision = "k1033_topic_counts"
down_revision = "k1011_bills_count_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
