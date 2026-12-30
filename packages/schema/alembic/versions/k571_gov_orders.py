"""Four more governor executive order lists (K-571, decision 0609).

South Carolina, Utah, Vermont, and West Virginia are read once a day, like the Federal Register
and the ten governor lists already covered. No table changes.
"""

from sqlfile import run_sql_file

revision = "k571_gov_orders"
down_revision = "k569_gov_orders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
