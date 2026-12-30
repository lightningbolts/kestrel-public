from sqlfile import run_sql_file

revision = "k907_monitoring_io"
down_revision = "k903_major_outage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
