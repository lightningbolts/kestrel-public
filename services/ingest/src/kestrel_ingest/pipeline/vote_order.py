"""Normalizer repair of display metadata on historical votes (K-860)."""

from datetime import datetime
from typing import Any

Order = tuple[int | None, datetime | None]


def fill_order(cur: Any, orders: dict[str, Order]) -> int:
    """Fill holes only, through the shared committer (AGENTS.md rule 2)."""
    from kestrel_ingest.pipeline.commit import fill_vote_order

    return fill_vote_order(cur, orders)
