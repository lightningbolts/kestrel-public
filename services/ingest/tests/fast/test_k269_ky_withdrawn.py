"""K-269 Kentucky bills withdrawn before they had a title (decision 0347), on the 30 pages the
production runs failed with "no Title row", recorded once from
`apps.legislature.ky.gov/record/26rs/` (tests/fixtures/ky_lrc/withdrawn). No test calls the site
(rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ky_lrc.parse import (
    LOWER,
    UPPER,
    WITHDRAWN_TITLE,
    ShapeChanged,
    parse_bill_page,
    snapshot,
)

WITHDRAWN = Path(__file__).resolve().parents[1] / "fixtures" / "ky_lrc" / "withdrawn"
KY = Path(__file__).resolve().parents[1] / "fixtures" / "ky_lrc"
PAGES = sorted(json.loads((WITHDRAWN / "manifest.json").read_text()))


def body(page: str) -> bytes:
    return gzip.decompress((WITHDRAWN / f"{page}.gz").read_bytes())


def test_the_recorded_set_is_the_failing_set() -> None:
    assert len(PAGES) == 30
    assert {"hb15.html", "hb37.html", "sb42.html"} <= set(PAGES)


@pytest.mark.parametrize("page", PAGES)
def test_every_withdrawn_page_parses(page: str) -> None:
    parsed = parse_bill_page(body(page), "26RS", page)
    assert parsed.title == WITHDRAWN_TITLE
    assert parsed.summary is None
    assert parsed.documents == ()
    assert parsed.votes_url is None
    assert parsed.sponsors
    ((day, (text,)),) = parsed.actions
    assert text == parsed.last_action
    assert text.endswith(": WITHDRAWN")
    snap = snapshot(parsed, session_identifier="2026RS", code="26RS", session_ended=True)
    (action,) = snap.actions
    assert action.acted_on == day == snap.introduced_on
    assert action.classification == ("withdrawal",)
    assert action.chamber_id == (LOWER if page.startswith("h") else UPPER)


def test_hb15_reads_as_open_states_stored_it() -> None:
    """Production holds HB 15 from Open States as 'Withdrawn.' with one action, '01/14/26:
    WITHDRAWN' on January 14 in the House, classed withdrawal, and four sponsors: the same
    title and action hash, so the takeover writes no event."""
    snap = snapshot(
        parse_bill_page(body("hb15.html"), "26RS", "hb15.html"),
        session_identifier="2026RS",
        code="26RS",
        session_ended=True,
    )
    assert snap.title == "Withdrawn."
    assert snap.identifier == "HB 15"
    (action,) = snap.actions
    assert (action.acted_on, action.chamber_id, action.description) == (
        date(2026, 1, 14),
        LOWER,
        "01/14/26: WITHDRAWN",
    )
    assert [s.name_raw for s in snap.sponsors] == [
        "L. Burke",
        "C. Aull",
        "G. Brown Jr.",
        "S. Stalker",
    ]


def test_a_page_with_no_title_that_is_not_withdrawn_still_stops() -> None:
    page = body("hb15.html")
    for other in (b"WITHDRAWN TODAY", b"to Judiciary (H)", b"withdrawn"):
        broken = page.replace(b"01/14/26: WITHDRAWN", b"01/14/26: " + other, 1)
        with pytest.raises(ShapeChanged, match="no Title row"):
            parse_bill_page(broken, "26RS", "hb15.html")
    with pytest.raises(ShapeChanged, match="no Title row"):
        parse_bill_page(page.replace(b"01/14/26: WITHDRAWN", b"", 1), "26RS", "hb15.html")
    with pytest.raises(ShapeChanged, match="no Title row"):
        parse_bill_page(
            page.replace(b"<th>Last Action</th>", b"<th>Status</th>"), "26RS", "hb15.html"
        )
    # A withdrawn Last Action does not excuse a missing title on a page with an action table.
    with_actions = page.replace(b"</table>", b'</table><a id="actions"></a>', 1)
    with pytest.raises(ShapeChanged, match="no Title row"):
        parse_bill_page(with_actions, "26RS", "hb15.html")


def test_a_titled_page_is_unchanged() -> None:
    hb1 = gzip.decompress((KY / "hb1.html.gz").read_bytes())
    assert parse_bill_page(hb1, "26RS", "hb1.html").title != WITHDRAWN_TITLE
