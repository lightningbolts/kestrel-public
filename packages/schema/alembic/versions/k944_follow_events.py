"""Follow events: rule deadlines and organization lobbying news (K-944, decision 0845)."""

from sqlfile import run_sql_file

revision = "k944_follow_events"
down_revision = "k957_lobby_rollup_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
