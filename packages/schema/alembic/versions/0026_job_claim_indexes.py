"""Indexes for the plain job claim.

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-26

The plain claim (kestrel_ingest.jobs) picked a due pending job and an expired lease in one
condition. No index fit it, so each claim sorted every pending job of its kinds on disk: about
200 GB of temp files in six days, which left the database too slow to serve the website. The claim
now picks the two apart. jobs_kind_claim gives the first due job of one kind, and
jobs_running_lease the running jobs whose lease ran out, which the expiry check also reads.
jobs_claim served only the old claim and goes.
"""

from sqlfile import run_sql_file

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
