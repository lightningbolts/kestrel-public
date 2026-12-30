from sqlfile import run_sql_file

revision = "k959_report_columns"
down_revision = "k959_report_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
