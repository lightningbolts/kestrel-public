"""F-18: Washington session cutoffs from the Legislature's cutoff calendars (decision 0135).

The calendars page and the 2019 to 2026 calendars, recorded once, give each year's seven
cutoffs; they are stored on the year's regular session, quietly, and a second run changes
nothing.
"""

from __future__ import annotations

import gzip
import io
from datetime import UTC, date, datetime
from typing import Any

import pytest
from kestrel_ingest.adapters.wa_wslws.cutoffs import (
    CUTOFF_CALENDARS_URL,
    REF,
    CalendarError,
    calendar_links,
    is_draft,
    load_cutoffs,
    parse_cutoffs,
    run_cutoffs,
    wanted_years,
)
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient
from kestrel_ingest.adapters.wa_wslws.sessions import run_session_dates
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.adapter import RawObject, RawPart
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ContentStream, DictionaryObject, NameObject

from .conftest import FIXTURES

CUTOFFS = FIXTURES / "cutoffs"
KINDS = (
    "policy_committee_origin",
    "fiscal_committee_origin",
    "floor_origin",
    "policy_committee_opposite",
    "fiscal_committee_opposite",
    "floor_opposite",
    "sine_die",
)
# Each calendar's dates, in the order above, as printed (checked by hand against each PDF).
EXPECTED = {
    2019: ("02-22", "03-01", "03-13", "04-03", "04-09", "04-17", "04-28"),
    2020: ("02-07", "02-11", "02-19", "02-28", "03-02", "03-06", "03-12"),
    2021: ("02-15", "02-22", "03-09", "03-26", "04-02", "04-11", "04-25"),
    2022: ("02-03", "02-07", "02-15", "02-24", "02-28", "03-04", "03-10"),
    2023: ("02-17", "02-24", "03-08", "03-29", "04-04", "04-12", "04-23"),
    2024: ("01-31", "02-05", "02-13", "02-21", "02-26", "03-01", "03-07"),
    2025: ("02-21", "02-28", "03-12", "04-02", "04-08", "04-16", "04-27"),
    2026: ("02-04", "02-09", "02-17", "02-25", "03-02", "03-06", "03-12"),
}


def _pdf(year: int) -> bytes:
    return gzip.decompress((CUTOFFS / f"{year}.pdf.gz").read_bytes())


def _rows(conn: Any, sql: str, args: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


@pytest.mark.parametrize("year", sorted(EXPECTED))
def test_each_calendar_parses_to_its_seven_cutoffs(year: int) -> None:
    cutoffs = parse_cutoffs(_pdf(year), year)
    assert [c.kind for c in cutoffs] == list(KINDS)
    assert tuple(c.on.strftime("%m-%d") for c in cutoffs) == EXPECTED[year]
    assert all(c.on.year == year for c in cutoffs)
    labels = {c.kind: c.label for c in cutoffs}
    assert labels["floor_origin"] == "House of Origin Cutoff"
    assert labels["sine_die"] == "Sine Die"


def test_the_page_lists_the_published_calendars_and_skips_the_draft() -> None:
    links = calendar_links(gzip.decompress((CUTOFFS / "cutoff-calendars.html.gz").read_bytes()))
    assert 2027 not in links  # the 2027 calendar is a draft
    assert links[2026] == "https://leg.wa.gov/media/b2akn2nz/2026-cutoff-calendar-short.pdf"
    assert set(wanted_years("2025-26")) == set(EXPECTED) <= set(links)


def test_a_calendar_for_another_year_is_refused() -> None:
    with pytest.raises(CalendarError):
        parse_cutoffs(_pdf(2025), 2026)


@pytest.mark.parametrize("year", sorted(EXPECTED))
def test_each_cutoff_carries_its_own_calendars_exceptions(year: int) -> None:
    notes = {c.kind: c.note for c in parse_cutoffs(_pdf(year), year)}
    floor = notes["floor_opposite"]
    assert floor is not None
    # 2019 to 2025 list amendments among the exceptions to the opposite house cutoff; 2026 not.
    assert ("amendments" in floor) == (year != 2026)
    assert "  " not in floor and "- " not in floor and "differences differences" not in floor
    policy = notes["policy_committee_origin"]
    assert notes["policy_committee_opposite"] == policy
    # 2019 and 2021 print no exception to the committee cutoffs.
    assert policy == (
        None
        if year in (2019, 2021)
        else "Except House fiscal committees and Senate Ways & Means and Transportation committees."
    )
    others = ("fiscal_committee_origin", "floor_origin", "fiscal_committee_opposite", "sine_die")
    assert all(notes[k] is None for k in others)


def _stamped(pdf: bytes) -> bytes:
    """`pdf` with DRAFT printed across its first page, as a draft calendar is marked."""
    w = PdfWriter(clone_from=io.BytesIO(pdf))
    page = w.pages[0]
    resources = page["/Resources"].get_object()
    if "/Font" not in resources:
        resources[NameObject("/Font")] = DictionaryObject()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    resources["/Font"].get_object()[NameObject("/FDraft")] = w._add_object(font)
    body = page.get_contents().get_data() + b"\nBT /FDraft 96 Tf 1 0 0 1 150 400 Tm (DRAFT) Tj ET"
    stream = ContentStream(None, w)
    stream.set_data(body)
    page.replace_contents(stream)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def test_a_calendar_whose_page_says_draft_is_not_stored(conn: Any) -> None:
    # The 2019 calendar is the adopted one: its page has no draft mark (only the file's
    # metadata keeps the working name "2019CutoffCalendarDRAFT.pdf"), and its last day is the
    # day the session table says the 2019 session adjourned.
    assert PdfReader(io.BytesIO(_pdf(2019))).metadata.title == "2019CutoffCalendarDRAFT.pdf"
    assert not any(is_draft(_pdf(y)) for y in EXPECTED)
    assert parse_cutoffs(_pdf(2019), 2019)[-1].on == date(2019, 4, 28)

    draft = _stamped(_pdf(2026))
    assert is_draft(draft)
    now = datetime.now(UTC)
    raw = RawObject(
        REF,
        (
            RawPart("cutoff-calendars", CUTOFF_CALENDARS_URL, now, 200, "text/html", _page()),
            RawPart("cutoff-calendar-2026", "https://leg.wa.gov/x.pdf", now, 200, None, draft),
        ),
    )
    ensure_wa(conn, "2025-2026")
    counts = load_cutoffs(conn, raw)
    assert (counts["drafts"], counts["calendars"], counts["cutoffs"]) == (1, 0, 0)
    assert _rows(conn, "select count(*) from core.session_cutoffs") == [(0,)]


class _Broken(FixtureClient):
    """The recorded site, with the 2020 calendar's link gone stale."""

    def get(self, url: str) -> Any:
        resp = super().get(url)
        if "2020" in url:
            return type(resp)(url, 404, None, b"")
        return resp


def test_payloads_fetched_before_a_failure_are_kept(conn: Any, store: LocalRawStore) -> None:
    """Rule 3: each payload is stored raw as it arrives, so the index page and the 2019
    calendar fetched before the 2020 link failed stay with the failed run."""
    ensure_wa(conn, "2025-2026")
    with pytest.raises(Exception, match="HTTP 404"):
        run_cutoffs(conn, _Broken(FIXTURES), store, "2025-26")
    stored = _rows(
        conn,
        "select o.url, r.status from ingest.raw_objects o join ingest.runs r on r.id = o.run_id",
    )
    assert sorted(stored) == sorted(
        [(CUTOFF_CALENDARS_URL, "failed"), (calendar_links(_page())[2019], "failed")]
    )
    assert _rows(conn, "select count(*) from core.session_cutoffs") == [(0,)]


def test_cutoffs_are_stored_on_the_regular_sessions_quietly(
    conn: Any, store: LocalRawStore
) -> None:
    ensure_wa(conn, "2025-2026")
    for ident in ("2019-2020", "2021-2022", "2023-2024"):
        conn.cursor().execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
            " values (%s, %s, %s, 'biennium', true)",
            (WA, ident, f"{ident} Biennium"),
        )
    conn.commit()
    run_session_dates(conn, FixtureClient(FIXTURES), store, "2025-26")  # the yearly sessions
    events = _rows(conn, "select count(*) from core.bill_events")

    counts = run_cutoffs(conn, FixtureClient(FIXTURES), store, "2025-26")
    assert counts == {
        "calendars": 8,
        "drafts": 0,
        "sessions_missing": 0,
        "cutoffs": 56,
        "cutoffs_written": 56,
    }
    rows = _rows(
        conn,
        "select s.identifier, c.kind, c.chamber_id, c.cutoff_on, s.start_date, c.source_url"
        " from core.session_cutoffs c join core.sessions s on s.id = c.session_id"
        " order by c.cutoff_on",
    )
    assert len(rows) == 56
    for year, dates in EXPECTED.items():
        mine = [r for r in rows if r[0] == str(year)]
        assert [r[1] for r in mine] == list(KINDS)
        assert tuple(r[3].strftime("%m-%d") for r in mine) == dates
        assert {r[2] for r in mine} == {None}  # both chambers
        assert {r[5] for r in mine} == {calendar_links(_page())[year]}
        # The calendar's first day is the day the session table says the session convened.
        assert mine[0][4] == _first_day(year)
    assert _rows(conn, "select count(*) from core.bill_events") == events
    # Raw first (rule 3): the page and the eight calendars, one stored row each.
    stored = {r[0] for r in _rows(conn, "select url from ingest.raw_objects")}
    assert {calendar_links(_page())[y] for y in EXPECTED} | {CUTOFF_CALENDARS_URL} <= stored

    before = _rows(conn, "select id, session_id, kind, cutoff_on from core.session_cutoffs")
    again = run_cutoffs(conn, FixtureClient(FIXTURES), store, "2025-26")
    assert again["cutoffs_written"] == 0
    assert _rows(conn, "select id, session_id, kind, cutoff_on from core.session_cutoffs") == before


def test_a_year_whose_session_is_not_stored_is_counted_not_written(
    conn: Any, store: LocalRawStore
) -> None:
    ensure_wa(conn, "2025-2026")  # only the current biennium, before the sessions loader
    counts = run_cutoffs(conn, FixtureClient(FIXTURES), store, "2025-26")
    assert counts["calendars"] == 8
    assert counts["cutoffs_written"] == counts["cutoffs"]
    assert counts["sessions_missing"] == 8 - counts["cutoffs"] // 7
    assert _rows(conn, "select count(*) from core.bill_events") == [(0,)]


def _page() -> bytes:
    return gzip.decompress((CUTOFFS / "cutoff-calendars.html.gz").read_bytes())


def _first_day(year: int) -> date:
    return {
        2019: date(2019, 1, 14),
        2020: date(2020, 1, 13),
        2021: date(2021, 1, 11),
        2022: date(2022, 1, 10),
        2023: date(2023, 1, 9),
        2024: date(2024, 1, 8),
        2025: date(2025, 1, 13),
        2026: date(2026, 1, 12),
    }[year]
