"""Mark a version's text read by OCR from a scan.

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-25

A version whose PDF is a scan with no text layer is read by OCR (decision 0103). OCR misreads
characters, so core.bill_versions.text_from_ocr marks that text: no diff or "what changed"
summary is made from it, and the bill text page says where the text came from.
"""

from sqlfile import run_sql_file

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
