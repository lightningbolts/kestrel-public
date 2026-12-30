"""Index the bill ids of each person's live sponsorships (K-1237).

Revision ID: k1237_person_bill_ids
Revises: k1233_rule_activity
Create Date: 2026-12-29

The dot beside Followed legislators reads every bill the followed people sponsor. The index it used
holds no bill id, so each sponsorship cost a table page: seconds when they were not in memory, and
every workspace page waited for it (decision 1004).
"""

from sqlfile import run_sql_file

revision = "k1237_person_bill_ids"
down_revision = "k1233_rule_activity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
