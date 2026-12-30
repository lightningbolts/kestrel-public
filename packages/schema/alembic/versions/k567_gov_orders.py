"""Five more governor executive order lists (K-567, decision 0605).

Missouri, New York, North Carolina, Virginia, and Wisconsin are read once a day, like the
Federal Register and the six governor lists already covered. No table changes.
"""

from sqlfile import run_sql_file

revision = "k567_gov_orders"
down_revision = "k561_code_levels"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
