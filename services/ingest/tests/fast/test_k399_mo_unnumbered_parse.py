"""K-399 The Senate's day list with prefiled bills it has not numbered yet (decision 0458).

`daily-20261202` is the Senate's DailyActions page of December 2, 2026 (2027 session), as served
and stored raw in production: six prefiled Senate bills (billid 994 to 999) whose card number is
0 and whose header link says only `SB`. They cannot be keyed (AGENTS.md rule 6), so they are
left out and counted; every other check of the page stays as it was.
"""

from __future__ import annotations

import gzip
import re
from pathlib import Path

import pytest
from kestrel_ingest.adapters.mo_legislature.parse import ShapeChanged, parse_daily

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mo_legislature"


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


DEC2 = fixture("daily-20261202")
_CARD_AT = re.compile(rb'<div class="card card--with-footer[^"]*" id="card-')


def first_card(page: bytes) -> bytes:
    """The first bill card of a page, as served (up to the next card)."""
    starts = [m.start() for m in _CARD_AT.finditer(page)]
    return page[starts[0] : starts[1]]


def test_unnumbered_prefiled_bills_are_left_out_and_counted() -> None:
    assert b">6 Bills<" in DEC2 and DEC2.count(b'class="bill-card-header-link"') == 6
    cards = parse_daily(DEC2)
    assert list(cards) == [] and cards.unnumbered == 6


def test_the_day_count_still_counts_every_card() -> None:
    """The page's "6 Bills" counts the unnumbered cards too, so the count check compares it
    with every card on the page, numbered or not."""
    with pytest.raises(ShapeChanged, match="day count"):
        parse_daily(DEC2.replace(b">6 Bills<", b">5 Bills<"))
    with pytest.raises(ShapeChanged, match="day count"):
        parse_daily(DEC2.replace(b">6 Bills<", b">7 Bills<"))


def test_a_page_mixing_numbered_and_unnumbered_cards_returns_every_numbered_one() -> None:
    may14 = fixture("daily-20260514")
    numbered = parse_daily(may14)
    unnumbered = first_card(DEC2)
    at = _CARD_AT.search(may14)
    assert at is not None
    mixed = may14[: at.start()] + unnumbered + may14[at.start() :]
    mixed = mixed.replace(b">39 Bills<", b">40 Bills<")
    cards = parse_daily(mixed)
    assert list(cards) == list(numbered) and len(cards) == 39 and cards.unnumbered == 1
    assert numbered.unnumbered == 0


def test_any_other_shape_problem_still_stops_the_parser() -> None:
    card = b'id="card-994-0"'
    link = re.compile(rb'(billid=994" target="_blank" class="bill-card-header-link">)\s*SB\s*<')
    # A numbered card whose link names no number.
    with pytest.raises(ShapeChanged, match="not a Missouri bill"):
        parse_daily(DEC2.replace(card, b'id="card-994-12"'))
    # A card numbered 0 whose link names a number: the two disagree.
    with pytest.raises(ShapeChanged, match="names SB 12"):
        parse_daily(link.sub(rb"\1SB 12<", DEC2))
    # A card numbered 0 whose link names no Missouri bill type.
    with pytest.raises(ShapeChanged, match="names 'XB'"):
        parse_daily(link.sub(rb"\1XB<", DEC2))
    # The action count of an unnumbered card is still read.
    with pytest.raises(ShapeChanged, match="no bill link or action count"):
        parse_daily(DEC2.replace(b">1 Action<", b">1 Acts<", 1))
    with pytest.raises(ShapeChanged, match="heading"):
        parse_daily(DEC2.replace(b"Senate Action - 2027", b"Senate Activity"))
