"""K-941 rules search: an index matching the rules pages' filing order (decision 0842).

The new-filings list orders by filed_on DESC NULLS LAST, published_on DESC NULLS LAST,
document_number DESC within a jurisdiction. K-938's rule_filings_filed index has a different
null placement and no published_on column, so it cannot serve that order without a sort.
"""

from sqlfile import run_sql_file

revision = "k941_rules_search"
down_revision = "k942_federal_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
