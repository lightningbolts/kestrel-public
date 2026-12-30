"""The home page's lists cite each source's own legislature's newest read (K-320).

Revision ID: k320_home_sources
Revises: k317_runs_finished_idx
Create Date: 2026-11-30

ml.home_national() took an action's or a roll call's read time as the newest succeeded run of its
adapter in any legislature, so a multi-state adapter (Open States) showed whichever state ran
last. It now reads only runs of the row's own legislature, or runs that name none (decision 0393).
"""

from sqlfile import run_sql_file

revision = "k320_home_sources"
down_revision = "k317_runs_finished_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
