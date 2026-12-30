from sqlfile import run_sql_file

revision = "k958_member_vote_pairs"
down_revision = "k976_bill_lobby_summary"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
