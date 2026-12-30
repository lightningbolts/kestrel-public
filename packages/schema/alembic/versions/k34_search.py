"""Indexes for the global search: bills by number, committees by name.

Revision ID: k34_search
Revises: 0003
Create Date: 2026-11-21

A bill number in a search matches the key (AGENTS.md rule 6) across every session and state, so
base_number gets its own index; committee names get a trigram index like people and orgs.
docs/decisions/0041-search-and-keys.md.
"""

from sqlfile import run_sql_file

revision = "k34_search"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
