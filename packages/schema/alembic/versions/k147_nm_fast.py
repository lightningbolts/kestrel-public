"""New Mexico fast adapter freshness target (K-147, decision 0382).

Revision ID: k147_nm_fast
Revises: k302_pr_sponsor_names
Create Date: 2026-11-30

The `nm-nmlegis` adapter posts the Legislation Listing's search once a cron start in session and
reads the pages of the measures whose action string changed.
"""

from sqlfile import run_sql_file

revision = "k147_nm_fast"
down_revision = "k302_pr_sponsor_names"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
