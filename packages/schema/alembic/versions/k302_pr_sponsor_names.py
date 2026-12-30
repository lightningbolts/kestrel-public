"""Keep the people source's other names; drop Puerto Rico sponsor rows that name no sponsor
(K-302, decision 0377).

Revision ID: k302_pr_sponsor_names
Revises: k300_diff_versions_jobs
Create Date: 2026-11-30

The openstates/people files give Puerto Rico members by the nickname they go by ("Rafy Santos")
and their legal names in other_names and in their profile URLs. core.person_other_names keeps
those names for the sponsor and cast matcher. Puerto Rico's sponsor lists also carry statuses
("Retirada por su Autor"), events ("Inspección Ocular: ..."), SUTRA's page title after a name,
and party delegations ("Miembros PNP"): the stored rows are deleted, cut, or classed.
"""

from sqlfile import run_sql_file

revision = "k302_pr_sponsor_names"
down_revision = "k300_diff_versions_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
