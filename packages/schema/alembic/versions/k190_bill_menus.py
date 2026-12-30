"""The bill list's sponsor and subject menus kept ahead of time (K-190, decision 0275).

Revision ID: k190_bill_menus
Revises: k181_merge_heads
Create Date: 2026-11-27

On a cache miss the public bill list built each chosen legislature's sponsor menu by counting
every current member's sponsorships (4.7 seconds for Illinois) and its subject menu by reading
every bill of the current session (1.7 seconds for New York). ml.bill_menus holds one row per
legislature with both counts, written by kestrel_ml.dashboards when it recounts that legislature.
"""

from sqlfile import run_sql_file

revision = "k190_bill_menus"
down_revision = "k181_merge_heads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
