"""One executive order as a source lists it (K-60, decision 0071).

A parser turns one list payload into `OrderSnap`s; the normalizer (`orders.store`) compares each
with the stored row and writes only a change (AGENTS.md rule 4). Fetch metadata (fetch time, raw
object, run) stays out of the snapshot, so it never moves `changed_at`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

# core.executive_orders.status. 'superseded' is kept apart from 'rescinded' because Washington
# lists both and a reader asks "what replaced it?" only of the first.
Status = Literal["in_effect", "rescinded", "expired", "superseded"]
STATUSES: tuple[Status, ...] = ("in_effect", "rescinded", "expired", "superseded")

# core.executive_orders.order_type (K-169, decision 0596). A source that prints only
# "executive order" omits the field, so the snapshot's default is executive_order.
OrderType = Literal[
    "executive_order",
    "proclamation",
    "memorandum",
    "executive_directive",
    "administrative_order",
]
ORDER_TYPES: tuple[OrderType, ...] = (
    "executive_order",
    "proclamation",
    "memorandum",
    "executive_directive",
    "administrative_order",
)


class OrderParseError(ValueError):
    """One listed order could not be read. The rest of the page still loads."""


class OrderSkipped(Exception):
    """A listed row that is not an order Kestrel stores (decision 0268): a Federal Register
    correction, an unnumbered presidential order, or a Washington row with no status. The run
    counts it by `reason` instead of logging an error, so a correct page is not 'partial'."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class OrderSnap:
    number: str  # '14438', '25-01'
    title: str
    signed_on: date  # in the jurisdiction's own zone (rule 7); sources print a bare date
    issued_by: str | None  # the President or Governor who signed it
    status: Status
    source_status: str | None  # the source's own wording, such as 'Active - Supersedes 13-02'
    notes: str | None  # Federal Register disposition notes
    published_on: date | None  # Federal Register publication date
    citation: str | None  # '91 FR 68007'
    source_url: str  # the order's page (federal) or PDF (Washington) on the official site
    text_url: str | None  # where its full text is read from
    order_type: OrderType = "executive_order"  # sources that say only "executive order" omit it


@dataclass
class ListPage:
    orders: list[OrderSnap] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)  # (where, message)
    skipped: dict[str, int] = field(default_factory=dict)  # OrderSkipped reason -> rows
    next_url: str | None = None  # federal: the next page
    last_page: int = 0  # Washington: the pager's last page number (0-based)
