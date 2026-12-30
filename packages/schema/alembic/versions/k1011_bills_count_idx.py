from sqlfile import run_sql_file

revision = "k1011_bills_count_idx"
down_revision = "k991_prefix_and_vacuum"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
