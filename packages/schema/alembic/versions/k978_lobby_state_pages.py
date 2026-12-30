from sqlfile import run_sql_file

revision = "k978_lobby_state_pages"
down_revision = "k958_member_vote_pairs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
