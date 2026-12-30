"""Request pacing per host, shared by every machine that fetches (decision 0078).

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-23

One new ingest table, ingest.host_pacing: the next free request slot for each host, so the worker
server and the archbox together send at most one request per second to a host (rule 12).
docs/decisions/0078-archbox-text-workers.md
"""

from sqlfile import run_sql_file

revision = "0016"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
