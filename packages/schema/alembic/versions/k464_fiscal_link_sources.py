"""Fiscal note links that bill adapters read (K-464, decision 0517).

Revision ID: k464_fiscal_link_sources
Revises: k462_member_party_unity
Create Date: 2026-12-04

Two more fiscal offices whose notes Kestrel links to but does not parse: Maryland's Department of
Legislative Services (`md-dls`), named on each bill page the Maryland adapter reads, and New
Jersey's Office of Legislative Services (`nj-ols`), listed in the text database the New Jersey
adapter reads.
"""

from sqlfile import run_sql_file

revision = "k464_fiscal_link_sources"
down_revision = "k462_member_party_unity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
