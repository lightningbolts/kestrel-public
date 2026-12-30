"""The insights job may read passage odds (K-16).

Revision ID: k16_workspace_insights
Revises: k13_ingest_health
Create Date: 2026-11-20

The workspace dashboard job (kestrel_ingest.insights) runs as kestrel_ingest and precomputes the
"Biggest movers" panel from ml.predictions (spec section 7), so it needs read access to that one
ml table. It writes only app.ws_pipeline and app.ws_panels. docs/decisions/0021.
"""

from sqlfile import run_sql_file

revision = "k16_workspace_insights"
down_revision = "k13_ingest_health"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
