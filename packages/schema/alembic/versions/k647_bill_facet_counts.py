"""Add ml.bill_facet_counts: bills by session, chamber, classification, and stage (K-647).

Revision ID: k647_bill_facet_counts
Revises: k606_district_kind
Create Date: 2026-12-08

/bills counted a list filtered by chamber, type, or stage live over core.bills, past the 2 s web
statement ceiling (decision 0500). The hourly dashboards job (kestrel_ml.dashboards) keeps these
counts with ml.bill_counts, so the page sums stored rows instead (rule 25).
"""

from sqlfile import run_sql_file

revision = "k647_bill_facet_counts"
down_revision = "k606_district_kind"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
