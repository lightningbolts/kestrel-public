"""The database's migration revision, readable by the worker roles (K-252).

Revision ID: k252_schema_revision
Revises: k246_lda_filings
Create Date: 2026-11-28

`ingest.schema_revision()` returns the Alembic revisions the database records, so a worker job
can refuse to start while the database is behind its code (kestrel_ingest.schema_guard,
decision 0328).
"""

from sqlfile import run_sql_file

revision = "k252_schema_revision"
down_revision = "k246_lda_filings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
