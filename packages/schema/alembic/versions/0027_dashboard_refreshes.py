"""When each public dashboard and district map was last counted (decision 0146).

Revision ID: 0027
Revises: 0026
Create Date: 2026-11-26

The hourly dashboard job recounted every legislature and every map each hour, whether or not
anything it reads had changed. Its reads were the largest load on the database's disk, and they
left the website slow. ml.dashboard_refreshes records, per scope, the day it was counted for and
when the count began, so the job recounts a scope only when a run since then may have changed
what it reads, or the day has turned. Written only by kestrel_ml.dashboards, as kestrel_ml.
"""

from sqlfile import run_sql_file

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
