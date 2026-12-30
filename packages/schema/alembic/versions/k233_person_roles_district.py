"""Person roles by district (K-233, decision 0311).

Revision ID: k233_person_roles_district
Revises: k232_ga_legis_freshness
Create Date: 2026-11-28

A roll call's District map names the districts no cast is placed on and says why (vacant on the
vote date, or held by a delegate): one indexed lookup of each such district's roles.
"""

from sqlfile import run_sql_file

revision = "k233_person_roles_district"
down_revision = "k232_ga_legis_freshness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
