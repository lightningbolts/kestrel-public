"""The MapLibre map's figures (K-27).

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-23

Four new figure measures for the map's district overlays and the Representation mode, and the
district tables drop the SVG outlines the PMTiles layers replace: each map and district keeps its
bounding box, and each district its figures by overlay.
docs/decisions/0082-maplibre-map.md
"""

from sqlfile import run_sql_file

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file(__file__)


def downgrade() -> None:
    raise NotImplementedError("Kestrel migrations go forward only. Write a new revision.")
