from pathlib import Path

from alembic import op

revision = "k879_statute_search"
down_revision = "k874_latency_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(Path(__file__).with_suffix(".sql").read_text())


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
