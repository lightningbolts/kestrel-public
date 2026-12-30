"""Cited summaries in English and Spanish (K-72, spec section 18 B11, decision 0251).

Revision ID: k72_cited_summaries
Revises: k103_bill_identifier_stats
Create Date: 2026-11-26

Each sentence of a cited summary is stored with the lines it comes from, in core.summary_sentences.
core.summaries gains its language, which joins the cache key, and whether its sentences are cited.
"""

from sqlfile import run_sql_file

revision = "k72_cited_summaries"
down_revision = "k68_after_enactment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
