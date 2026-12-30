"""K-359 sponsor kinds as each official source labels them (decision 0430).

The production audit of 2026-12-01 found Iowa, Kansas, Oklahoma, Rhode Island and Vermont with
several `primary` sponsors per bill and no `cosponsor`. These tests read what each source prints,
from pages recorded once (tests/fixtures/k359/README.md, rule 14), and pin the kinds Kestrel
stores for it:

* Iowa, Kansas and Rhode Island print one undivided list of sponsors. Every name stays primary.
* Vermont prints a lead sponsor and then "Additional Sponsors". The lead sponsor is primary and
  the rest are cosponsors, which the Open States reader stores when the scraper marks them so.
* Oklahoma's bill pages, which label principal authors and co-authors, are disallowed to us by
  www.oklegislature.gov's robots.txt, so no Kestrel code reads them.

No test calls a live source.
"""

from __future__ import annotations

import gzip
import io
import json
import re
from html.parser import HTMLParser
from pathlib import Path

from kestrel_ingest import robots
from kestrel_ingest.adapters.ia_legis import parse as ia
from kestrel_ingest.adapters.ks_kslegislature import parse as ks
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, live_user_agent
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import _Chambers, sponsor_snaps
from pypdf import PdfReader

TESTS = Path(__file__).resolve().parent
K359 = TESTS / "fixtures" / "k359"
KS = TESTS / "fixtures" / "ks_kslegislature"


def kinds(snaps: object) -> list[tuple[str, str]]:
    return [(s.name_raw, s.kind) for s in snaps]  # type: ignore[attr-defined]


# --- Iowa: "By A, B and C" -----------------------------------------------------------------------


def test_iowa_prints_one_list_so_every_sponsor_is_primary() -> None:
    body = gzip.decompress((K359 / "ia-history-SF100.html.gz").read_bytes())
    history = ia.parse_history(body, ia.bill_name("SF 100"))
    names = [
        "Staed",
        "Winckler",
        "Blake",
        "Knox",
        "Townsend",
        "Donahue",
        "Quirmbach",
        "Petersen",
        "Dotzler",
        "Weiner",
    ]
    assert kinds(history.sponsors) == [(n, "primary") for n in names]
    assert [s.ordinal for s in history.sponsors] == list(range(1, 11))
    assert {s.chamber_id for s in history.sponsors} == {"ia-upper"}


# --- Kansas: ORIGINAL_SPONSOR and SPONSOR_NAMES ------------------------------------------------


def _ks_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for path in sorted(KS.glob("bills-*.json.gz")):
        rows.extend(json.loads(gzip.decompress(path.read_bytes()))["results"])
    return rows


def test_kansas_names_its_original_sponsors_as_its_current_ones() -> None:
    rows = _ks_rows()
    assert len(rows) == 1483  # every bill of the 2025-2026 biennium
    assert all(r["ORIGINAL_SPONSOR"] == r["SPONSOR_NAMES"] for r in rows)
    several = [r for r in rows if len(r["ORIGINAL_SPONSOR"] or []) > 1]  # type: ignore[arg-type]
    assert len(several) == 161
    # So every sponsor the API names is an original sponsor, and primary.
    assert all(s.kind == "primary" for r in rows for s in ks.sponsors(r))


def test_kansas_hb_2001_has_three_primary_sponsors() -> None:
    row = next(r for r in _ks_rows() if r["BILLNO"] == "HB2001")
    assert kinds(ks.sponsors(row)) == [
        ("Fairchild", "primary"),
        ("Rhiley", "primary"),
        ("Xu", "primary"),
    ]


def test_a_kansas_sponsor_added_after_introduction_is_a_cosponsor() -> None:
    row = {
        "ORIGINAL_SPONSOR": ["Representative Fairchild"],
        "SPONSOR_NAMES": ["Representative Fairchild", "Senator Tyson"],
    }
    assert kinds(ks.sponsors(row)) == [("Fairchild", "primary"), ("Tyson", "cosponsor")]


# --- Rhode Island: "Introduced By: Representatives A, B, ... and J" -----------------------------


def test_rhode_island_prints_one_list_so_every_sponsor_is_primary() -> None:
    reader = PdfReader(io.BytesIO((K359 / "ri-H7100.pdf").read_bytes()))
    text = " ".join(reader.pages[0].extract_text().split())
    m = re.search(r"Introduced By: Representatives (.*?) Date Introduced", text)
    assert m is not None
    names = [n.strip() for n in re.split(r",\s*(?:and\s+)?", m[1])]
    assert names == [
        "Bennett",
        "Corvese",
        "Potter",
        "DeSimone",
        "Solomon",
        "Casimiro",
        "Shanley",
        "Noret",
        "Dawson",
        "Read",
    ]
    # Nothing on the page marks a lead or a co-sponsor, and the Open States scraper stores each
    # name as a primary sponsor: the reader keeps them primary.
    assert "cosponsor" not in text.lower() and "co-sponsor" not in text.lower()
    rows = [("ocd-bill/x", n, True, None, None) for n in names]
    snaps = sponsor_snaps(_Chambers(JURISDICTIONS["ri"], {}), rows)
    assert {s.kind for s in snaps} == {"primary"} and len(snaps) == 10


def test_rhode_islands_status_site_is_closed_to_crawlers() -> None:
    rules = robots.parse((K359 / "ri-status-robots.txt").read_text())
    assert not rules.can_fetch(live_user_agent_or_recording(), "/")


# --- Vermont: a lead sponsor, then "Additional Sponsors" ----------------------------------------


class _SponsorList(HTMLParser):
    """The items of the bill status page's `#bill-sponsors-list`: ('name', text) for a sponsor
    link and ('label', text) for a span such as "Additional Sponsors"."""

    def __init__(self) -> None:
        super().__init__()
        self.inside = False
        self.tag: str | None = None
        self.items: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "ul" and ("id", "bill-sponsors-list") in attrs:
            self.inside = True
        elif self.inside and tag in ("a", "span"):
            self.tag = tag

    def handle_endtag(self, tag: str) -> None:
        if tag == "ul":
            self.inside = False
        if tag == self.tag:
            self.tag = None

    def handle_data(self, data: str) -> None:
        if self.inside and self.tag and data.strip():
            kind = "name" if self.tag == "a" else "label"
            self.items.append((kind, " ".join(data.split())))


def test_vermont_prints_a_lead_sponsor_and_additional_sponsors() -> None:
    page = _SponsorList()
    page.feed(gzip.decompress((K359 / "vt-status-H.1.html.gz").read_bytes()).decode())
    assert page.items == [
        ("name", "Rep. Martin LaLonde"),
        ("label", "Additional Sponsors"),
        ("name", "Rep. Brian Cina"),
        ("name", "Rep. Carol Ode"),
        ("name", "Rep. Laura Sibilia"),
    ]


def test_vermonts_additional_sponsors_are_stored_as_cosponsors() -> None:
    """The rows the Open States scraper writes once it reads the "Additional Sponsors" label
    (decision 0430): the lead sponsor primary, the rest not."""
    rows = [
        ("ocd-bill/x", "Martin LaLonde", True, None, None),
        ("ocd-bill/x", "Brian Cina", False, None, None),
        ("ocd-bill/x", "Carol Ode", False, None, None),
        ("ocd-bill/x", "Laura Sibilia", False, None, None),
    ]
    snaps = sponsor_snaps(_Chambers(JURISDICTIONS["vt"], {}), rows)
    assert kinds(snaps) == [
        ("Martin LaLonde", "primary"),
        ("Brian Cina", "cosponsor"),
        ("Carol Ode", "cosponsor"),
        ("Laura Sibilia", "cosponsor"),
    ]


# --- Oklahoma: the bill pages are disallowed ----------------------------------------------------


def live_user_agent_or_recording() -> str:
    """The rule 13 User-Agent; the recording one when the live settings are not set."""
    try:
        return live_user_agent()
    except Exception:
        return FIXTURE_RECORDING_USER_AGENT


def test_oklahomas_bill_pages_are_closed_to_kestrel() -> None:
    rules = robots.parse((K359 / "ok-robots.txt").read_text())
    agent = live_user_agent_or_recording()
    for path in (
        "/BillInfo.aspx?Bill=HB1001&Session=2600",
        "/cf_pdf/2025-26%20INT/hB/HB1001%20INT.PDF",
    ):
        assert not rules.can_fetch(agent, path)
