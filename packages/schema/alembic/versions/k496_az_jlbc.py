"""Arizona's fiscal notes as link-only packages (K-496, decision 0546).

Revision ID: k496_az_jlbc
Revises: k488_az_fast
Create Date: 2026-12-05

The Arizona fast adapter names each bill's fiscal notes from the legservice `BillInfo` answer
(document type F, written by the Joint Legislative Budget Committee). They are stored as
link-only rows of core.fiscal_note_packages under the source `az-jlbc`.
"""

from sqlfile import run_sql_file

revision = "k496_az_jlbc"
down_revision = "k488_az_fast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
