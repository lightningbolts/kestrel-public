from sqlfile import run_sql_file

revision = "k991_prefix_and_vacuum"
down_revision = "k978_lobby_state_pages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
