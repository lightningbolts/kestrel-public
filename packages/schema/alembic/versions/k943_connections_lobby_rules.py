from sqlfile import run_sql_file

revision = "k943_connections_lobby_rules"
down_revision = "k941_rules_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
