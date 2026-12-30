"""The Utah fast adapter's freshness target (K-132, decision 0167).

Revision ID: k132_ut_legislature
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

`ut-legislature` reads a watch set of at most 25 bills every 5 minutes at le.utah.gov's
10-second Crawl-delay, so its target is 5 minutes in session. Other bills follow within an hour
through the glen billlist once the Legislature's key is set. Open States keeps its own 6-hour row
for Utah as the backstop.
"""

from sqlfile import run_sql_file

revision = "k132_ut_legislature"
down_revision = "k131_ia_legis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
