from sqlfile import run_sql_file

revision = "k957_lobby_rollup_state"
down_revision = "k943_connections_lobby_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
