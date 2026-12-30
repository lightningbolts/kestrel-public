"""K-421: the South Carolina version lists the K-133 parser could not read (decision 0479).

Five bill pages recorded on 2026-12-03 from scstatehouse.gov (tests/fixtures/sc_statehouse):
H 3969, H 5164 and H 5182 list their printed versions as relative links on the older page
layout; H 4025 and H 5126 (the 2025 and 2026 appropriations acts) index the act's parts under
the version heading and list no printed version.
"""

from __future__ import annotations

from datetime import date

import pytest
from kestrel_ingest.adapters.sc_statehouse import parse

from fast import sc_fixtures as sc

PREVER = "https://www.scstatehouse.gov/sess126_2025-2026/prever/"


def _page(code: str) -> parse.Page:
    return parse.bill_page(sc.raw(f"page-{code}.html"), parse.page_url(2025, parse.bill_ref(code)))


def _expect(number: int, ymds: list[str]) -> tuple[tuple[str, date, str], ...]:
    return tuple(
        (
            f"{number}_{ymd}",
            date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:])),
            f"{PREVER}{number}_{ymd}.htm",
        )
        for ymd in ymds
    )


@pytest.mark.parametrize(
    ("code", "ymds"),
    [
        ("H3969", ["20250212", "20250227", "20250304", "20250306"]),
        (
            "H5164",
            ["20260211", "20260325", "20260326", "20260415", "20260507", "20260514"],
        ),
        ("H5182", ["20260212", "20260304", "20260305", "20260310"]),
    ],
)
def test_relative_version_links(code: str, ymds: list[str]) -> None:
    assert _page(code).versions == _expect(parse.bill_ref(code).number, ymds)


@pytest.mark.parametrize("code", ["H4025", "H5126"])
def test_an_appropriations_index_lists_no_version(code: str) -> None:
    assert _page(code).versions == ()


def test_the_snapshot_resolves_relative_links() -> None:
    entry = parse.ReportBill(
        bill=parse.bill_ref("H3969"),
        kind="General Bill",
        title="A title",
        sponsors=(parse.ReportSponsor("Ott", "1", "sc-lower", False),),
        actions=(parse.ReportAction(date(2025, 2, 12), "House", "Introduced and read first time"),),
    )
    snap = parse.snapshot(2025, entry, sc.raw("page-H3969.html"))
    assert [(v.source_version_key, v.version_date, str(v.url)) for v in snap.versions] == [
        (k, d, u) for k, d, u in _expect(3969, ["20250212", "20250227", "20250304", "20250306"])
    ]


def test_an_appropriations_act_keeps_its_bill_page() -> None:
    """With no printed version listed, the bill page is the one version (decision 0170)."""
    entry = parse.ReportBill(
        bill=parse.bill_ref("H4025"),
        kind="General Bill",
        title="Appropriations",
        sponsors=(parse.ReportSponsor("House Ways and Means", None, None, True),),
        actions=(parse.ReportAction(date(2025, 2, 20), "House", "Introduced and read first time"),),
    )
    snap = parse.snapshot(2025, entry, sc.raw("page-H4025.html"))
    assert [(v.source_version_key, str(v.url)) for v in snap.versions] == [
        ("4025", "https://www.scstatehouse.gov/sess126_2025-2026/bills/4025.htm")
    ]


def _with_list(code: str, old: str, new: str) -> bytes:
    page = sc.raw(f"page-{code}.html").decode("cp1252")
    assert old in page
    return page.replace(old, new, 1).encode("cp1252")


@pytest.mark.parametrize(
    ("code", "old", "new"),
    [
        # A version link to a document that is not a printed version.
        (
            "H3969",
            '<a href="../prever/3969_20250306.htm">3/6/2025</a><br>',
            '<a href="../prever/3969_20250306.pdf">3/6/2025</a><br>',
        ),
        # Text where the list should be.
        (
            "H5182",
            "<b>VERSIONS OF THIS BILL</b>\r\n<p>\r\n",
            "<b>VERSIONS OF THIS BILL</b>\r\n<p>See ",
        ),
        # A list in a table.
        (
            "H5164",
            '<a href="../prever/5164_20260211.htm">',
            '<table><tr><td><a href="../prever/5164_20260211.htm">',
        ),
        # An index of something other than the appropriations act.
        ("H4025", "APPROPRIATIONS ACT, R. 97", "SUPPLEMENTAL ACT, R. 97"),
        # The list's heading gone, its links still there.
        ("H3969", "<b>VERSIONS OF THIS BILL</b>", "<b>PRINTED VERSIONS</b>"),
    ],
)
def test_an_unknown_version_list_still_stops_the_parse(code: str, old: str, new: str) -> None:
    with pytest.raises(parse.ShapeChanged):
        parse.bill_page(_with_list(code, old, new), parse.page_url(2025, parse.bill_ref(code)))


def test_a_relative_link_needs_the_page_url() -> None:
    with pytest.raises(parse.ShapeChanged):
        parse.bill_page(sc.raw("page-H3969.html"))
