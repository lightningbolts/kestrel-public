"""Where a merged profile went, and which importer wrote a role.

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-25

A member who moved chambers was loaded as two people (finding F-02). The merge repair moves
everything onto one profile (decision 0107). Two columns keep that merge in place:

* core.people.merged_into names the surviving profile when the repair has to keep the empty one
  (a workspace follow or note, or a legislator score, still points at it), so the profile page
  can send a link to the old profile there.
* core.person_roles.source marks a role the Washington roster wrote ('wa-wslws'). The people
  imports replace only the roles with no source, so a daily Open States import keeps the House
  service the roster or the merge put on a profile Open States knows only as a senator.
"""

from sqlfile import run_sql_file

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
