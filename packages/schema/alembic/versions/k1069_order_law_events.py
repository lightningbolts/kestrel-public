"""Follow events for executive orders and changed code sections (K-1069, decision 0933)."""

from sqlfile import run_sql_file

revision = "k1069_order_law_events"
down_revision = "k1063_removed_sponsors"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
