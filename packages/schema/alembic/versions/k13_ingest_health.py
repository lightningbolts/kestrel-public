"""Adapter health snapshot, health alert incidents, and the freshness targets (K-13).

Revision ID: k13_ingest_health
Revises: k06_source_hashes
Create Date: 2026-11-20

The health job (kestrel_ingest.health) writes ingest.adapter_health every few minutes as
kestrel_ingest, and the public /health page reads it, so the page runs no heavy query (rule 25).
ingest.health_incidents records each alert once, so a stale adapter alerts once per incident and
once on recovery. docs/decisions/0019-k13-ingest-health.md
"""

from sqlfile import run_sql_file

revision = "k13_ingest_health"
down_revision = "k06_source_hashes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
