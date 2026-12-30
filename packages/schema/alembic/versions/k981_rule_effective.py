"""An index for the rules that take effect on a day (K-981, decision 0876)."""

from sqlfile import run_sql_file

revision = "k981_rule_effective"
down_revision = "k959_state_lobbying"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
