"""Precomputed party unity for the workspace vote and chamber pages (K-462, decision 0515).

Revision ID: k462_member_party_unity
Revises: k453_bill_type_figures
Create Date: 2026-12-04

The workspace vote page and chamber page joined core.party_unity, a plain view that works out a
party majority for every cast of the session. For a U.S. House roll call that read hit the
statement timeout in production, so every large chamber's workspace vote page failed. The
voting-record job (kestrel_ml.members) now writes each member's party unity per session and
chamber into ml.member_party_unity from the same pass that counts their party breaks, and the
pages read it (AGENTS.md rule 25).
"""

from sqlfile import run_sql_file

revision = "k462_member_party_unity"
down_revision = "k453_bill_type_figures"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
