"""Five more governor executive order lists (K-570, decision 0608).

Iowa, Louisiana, Maryland, Nevada, and New Mexico join the Federal Register, Washington, and
K-169 batch 1 in core.executive_orders. There is no table change: the table already takes any
jurisdiction. The five lists are read once a day, with a two-day freshness target.
"""

from sqlfile import run_sql_file

revision = "k570_gov_orders"
down_revision = "k571_gov_orders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
