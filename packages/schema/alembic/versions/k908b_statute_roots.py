from sqlfile import run_sql_file

revision = "k908b_statute_roots"
down_revision = "k908_ml_jobs_io"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
