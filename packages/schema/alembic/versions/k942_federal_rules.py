"""K-942 federal rules: Register RINs, dockets, comment URL, action, and filing agencies.

The Federal Register's rulemakings group by RIN then docket, and one document can name more
than one agency. K-938's rule_filings held neither, so this revision adds the two identifier
arrays, the action and comment link, and the joint-agency child table (decision 0843).
"""

from sqlfile import run_sql_file

revision = "k942_federal_rules"
down_revision = "k938_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
