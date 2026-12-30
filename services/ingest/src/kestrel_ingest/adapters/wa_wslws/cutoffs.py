"""Washington session cutoffs from the Legislature's cutoff calendars (F-18, decision 0135).

A cutoff is the day by which a bill must clear a stage or die for the session. The Legislature
publishes one cutoff calendar a year, a PDF linked from its "Cutoff calendars" page on
leg.wa.gov (no key; the site has no robots.txt rule against it). Each calendar lists every
day of the session with its day of the week and its day of session, and the cutoffs beside
their days.

For each year of the current biennium and the three before it whose calendar is published
(a calendar marked draft, on the index page or on its own page, is skipped) and whose regular
session is a stored child session ('2025' under '2025-2026', made by `wa_wslws.sessions`), this
stores the seven cutoffs in core.session_cutoffs, for both chambers, each with its calendar's
address and the exceptions that calendar prints:

    policy_committee_origin, fiscal_committee_origin, floor_origin,
    policy_committee_opposite, fiscal_committee_opposite, floor_opposite, sine_die

Every date is computed from the session's first day and the cutoff's day of session, and is
kept only when it matches the day of the month and the day of the week printed beside it, so a
misread line is refused rather than stored. A calendar that does not yield all seven fails the
run. The House's own committee deadlines that some calendars add (2020) are House rules, not
cutoffs, and are left out.

    python -m kestrel_ingest.adapters.wa_wslws.cutoffs

Writes no events. A second run with the same calendars changes nothing but the run log.
"""

from __future__ import annotations

import io
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urljoin

from pypdf import PdfReader

from kestrel_ingest.adapters.wa_wslws.adapter import Fetcher, FetchFailed
from kestrel_ingest.adapters.wa_wslws.parse import SOURCE, biennium_identifier
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import set_cutoff
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runs import RunKind, finish_run, start_run, store_raw

CUTOFF_CALENDARS_URL = (
    "https://leg.wa.gov/bills-meetings-and-session/session/session-documents/cutoff-calendars/"
)
BIENNIUMS = 4  # the current biennium and the three before it
# The longest regular session the state constitution allows (Art. II, sec. 12): 105 days in an
# odd year, 60 in an even year. No calendar row reads past it.
LONG, SHORT = 105, 60

# The exceptions each calendar prints, read from that calendar: the wording changes from year
# to year (2019 and 2021 print no committee exception; 2026 drops amendments from the floor one).
_POLICY_NOTE = re.compile(
    r"except (House fiscal committees and Senate Ways & Means and Transportation committees)\."
)
_FLOOR_NOTES = (
    # 2020 to 2025: "Last day to consider opposite house bills (5 p.m.) (except ...)."
    (re.compile(r"opposite house bills \(5 ?p\.m\.\) ?\((except [^)]+)\)"), "{}."),
    # 2026: "Until 5 p.m., last day to consider opposite house bills with the exception of ..."
    (re.compile(r"opposite house bills with the (exception of [^.]+)\."), "With the {}."),
    # 2019, 2021: only the note "After 5:00 p.m. on the 94th day, only ... may be considered."
    (re.compile(r"(After 5:00 ?p\.m\. on the \d+(?:st|nd|rd|th) day, only [^.]+?"
                r" may be considered)\."), "{}."),
)  # fmt: skip
# A visible draft mark on the page: a calendar the Legislature has not adopted.
_DRAFT = re.compile(r"\bdraft\b|subject to change", re.I)


@dataclass(frozen=True)
class Kind:
    kind: str
    label: str  # the calendar's own name for the cutoff
    note: str | None  # which of the calendar's exceptions applies: "policy", "floor", or none
    # Lower case, spaces removed. The newer calendars name the cutoff; the 2020, 2022, and 2024
    # calendars only describe it.
    marks: tuple[str, ...]


# Order matters: the opposite-house cutoffs are tested before the house-of-origin ones, whose
# names they contain.
KINDS = (
    Kind(
        "policy_committee_opposite",
        "Policy Committee Cutoff - Opposite House",
        "policy",
        ("policycommitteecutoff-oppositehouse", "readincommitteereportsfromoppositehouse"),
    ),
    Kind(
        "fiscal_committee_opposite",
        "Fiscal Committee Cutoff - Opposite House",
        None,
        ("fiscalcommitteecutoff-oppositehouse", "readinoppositehousecommitteereports"),
    ),
    Kind(
        "floor_opposite",
        "Opposite House Cutoff",
        "floor",
        ("oppositehousecutoff", "consideroppositehousebills"),
    ),
    Kind(
        "policy_committee_origin",
        "Policy Committee Cutoff",
        "policy",
        ("policycommitteecutoff.", "readincommitteereportsinhouseoforigin"),
    ),
    Kind(
        "fiscal_committee_origin",
        "Fiscal Committee Cutoff",
        None,
        ("fiscalcommitteecutoff.", "readincommitteereportsfromhousefiscal"),
    ),
    Kind(
        "floor_origin",
        "House of Origin Cutoff",
        None,
        ("houseoforigincutoff", "considerbillsinhouseoforigin"),
    ),
)
SINE_DIE = Kind("sine_die", "Sine Die", None, ("lastdayallowedforregularsession",))
ALL_KINDS = tuple(k.kind for k in KINDS) + (SINE_DIE.kind,)

_WEEKDAYS = {"M": 0, "T": 1, "W": 2, "Th": 3, "F": 4, "S": 5, "Su": 6}
# A calendar row: day of the month, day of the week, day of session. The PDF text can drop or
# add spaces inside a row ('1F47', '13 W 5 9'), so the day of session is read digit by digit.
# A lookahead, so rows run together ('1 Su 492 M 50') are each tried; the date check below
# throws out the wrong readings.
_ROW_START = re.compile(r"(?=(\d{1,2})\s*(Su|Th|M|T|W|F|S)(?![a-z])\s*\d)")
_FIRST_DAY = re.compile(r"January\s*(\d{1,2})\s*(?:Su|Th|M|T|W|F|S)\s*1(?!\d)")
_TITLE = re.compile(r"(\d{4})\s+Session\s+Cutoff\s+Calendar")
_LINK = re.compile(r'href="([^"]*?/media/[^"]+?\.pdf)"', re.I)


class CalendarError(ValueError):
    """A calendar that does not read as expected; the run fails instead of storing a guess."""


@dataclass(frozen=True)
class Cutoff:
    kind: str
    on: date
    label: str
    note: str | None  # the calendar's own exceptions to this cutoff


def calendar_links(page: bytes, base: str = CUTOFF_CALENDARS_URL) -> dict[int, str]:
    """The published (not draft) calendar of each year on the index page, by year."""
    out: dict[int, str] = {}
    for href in _LINK.findall(page.decode("utf-8", "replace")):
        name = href.rsplit("/", 1)[-1].lower()
        years = re.findall(r"(?<!\d)(\d{4})(?!\d)", name)
        if "draft" in name or len(years) != 1:
            continue
        out.setdefault(int(years[0]), urljoin(base, href))
    return out


def is_draft(pdf: bytes) -> bool:
    """The calendar's page says it is a draft (a watermark in any direction, or "subject to
    change"). A draft is not stored. The file's metadata is not read: the adopted 2019 calendar
    still carries its working file name, "2019CutoffCalendarDRAFT.pdf"."""
    pages = PdfReader(io.BytesIO(pdf)).pages
    return any(_DRAFT.search(p.extract_text() or "") for p in pages)


def _clean(note: str) -> str:
    note = re.sub(r"(\w)- (\w)", r"\1\2", note)  # a word broken at a line end: 'amend- ments'
    note = re.sub(r"\b(\w+) \1\b", r"\1", note)  # a word printed twice: 'differences differences'
    note = note.replace("5:00p.m.", "5:00 p.m.")
    return note[0].upper() + note[1:]


def _notes(plain: str, year: int) -> dict[str, str | None]:
    """The calendar's own exceptions to its committee cutoffs and its opposite house cutoff."""
    text = re.sub(r"\s+", " ", plain)
    policy = _POLICY_NOTE.search(text)
    floor = next(
        (
            shape.format(m.group(1))
            for pattern, shape in _FLOOR_NOTES
            if (m := pattern.search(text))
        ),
        None,
    )
    if floor is None:
        raise CalendarError(f"{year}: no exceptions to the opposite house cutoff")
    return {
        "policy": _clean(f"Except {policy.group(1)}.") if policy else None,
        "floor": _clean(floor),
    }


def _rows(line: str, first: date) -> list[tuple[int, date]]:
    """The calendar rows in `line` whose day of session, counted from `first`, lands on the
    day of the month and day of the week printed with it: (day of session, date)."""
    out = []
    for m in _ROW_START.finditer(line):
        dom, dow = int(m.group(1)), _WEEKDAYS[m.group(2)]
        digits = ""
        j = m.end(2)
        while j < len(line) and line[j] == " ":
            j += 1
        # Up to three digits, which may be split by single spaces.
        while j < len(line) and len(digits) < 3:
            if line[j].isdigit():
                digits += line[j]
            elif not (line[j] == " " and j + 1 < len(line) and line[j + 1].isdigit()):
                break
            j += 1
        for n in range(len(digits), 0, -1):
            day = int(digits[:n])
            if day < 1:
                continue
            on = first + timedelta(days=day - 1)
            if on.day == dom and on.weekday() == dow:
                out.append((m.start(), on))
                break
    return out


def parse_cutoffs(pdf: bytes, year: int) -> list[Cutoff]:
    """The seven cutoffs of the `year` calendar. Raises CalendarError when one is missing, read
    twice with two dates, or the calendar is for another year."""
    pages = PdfReader(io.BytesIO(pdf)).pages
    plain = "\n".join(p.extract_text() or "" for p in pages)
    title = _TITLE.search(plain)
    if not title or int(title.group(1)) != year:
        raise CalendarError(f"{year}: not the {year} cutoff calendar")
    first_m = _FIRST_DAY.search(plain)
    if not first_m:
        raise CalendarError(f"{year}: no first day of session")
    first = date(year, 1, int(first_m.group(1)))
    notes = _notes(plain, year)

    lines = [
        re.sub(r"\s+", " ", ln).strip()
        for p in pages
        for ln in (p.extract_text(extraction_mode="layout") or "").splitlines()
    ]
    found: dict[str, date] = {}
    named: set[str] = set()
    for i, line in enumerate(lines):
        key = line.replace(" ", "").lower()
        for k in KINDS:
            at = min((key.find(m) for m in k.marks if m in key), default=-1)
            if at < 0:
                continue
            by_name = k.marks[0] in key
            # The row is on the cutoff's line, before its words; else the line after it.
            before = [on for pos, on in _rows(line, first) if _squeezed(line, pos) <= at]
            after = _rows(lines[i + 1], first) if i + 1 < len(lines) else []
            if k.kind in found and (not before or (k.kind in named and not by_name)):
                # The wrapped rest of a cutoff already read: in the newer calendars the
                # description runs on beside the next days' rows.
                break
            if by_name:
                named.add(k.kind)
            if before:
                on = before[-1]
            elif after:
                on = after[0][1]
            else:
                raise CalendarError(f"{year}: no date for {k.kind!r} in {line!r}")
            if found.setdefault(k.kind, on) != on:
                raise CalendarError(f"{year}: two dates for {k.kind!r}")
            break
    # Sine die is the calendar's last day, 'Last day allowed for regular session'.
    if not any(m in ln.replace(" ", "").lower() for ln in lines for m in SINE_DIE.marks):
        raise CalendarError(f"{year}: no last day of session")
    last = first + timedelta(days=(LONG if year % 2 else SHORT) - 1)
    days = [on for ln in lines for _, on in _rows(ln, first) if on <= last]
    found[SINE_DIE.kind] = max(days)
    missing = [k for k in ALL_KINDS if k not in found]
    if missing:
        raise CalendarError(f"{year}: missing {', '.join(missing)}")
    if sorted(found.values()) != [found[k] for k in _ORDER]:
        raise CalendarError(f"{year}: cutoffs out of order: {found}")
    by_kind = {k.kind: k for k in (*KINDS, SINE_DIE)}
    return [
        Cutoff(k, found[k], by_kind[k].label, notes[n] if (n := by_kind[k].note) else None)
        for k in _ORDER
    ]


_ORDER = (
    "policy_committee_origin",
    "fiscal_committee_origin",
    "floor_origin",
    "policy_committee_opposite",
    "fiscal_committee_opposite",
    "floor_opposite",
    "sine_die",
)


def _squeezed(line: str, pos: int) -> int:
    """`pos` in `line` as a position in the line with spaces removed."""
    return pos - line[:pos].count(" ")


def wanted_years(current: str) -> list[int]:
    """The years of the current biennium ('2025-26') and the three before it."""
    start = int(current[:4])
    return sorted(y for b in range(BIENNIUMS) for y in (start - 2 * b, start - 2 * b + 1))


def _get(client: Fetcher, name: str, url: str) -> RawPart:
    resp = client.get(url)
    if resp.status != 200:
        raise FetchFailed(f"{url}: HTTP {resp.status}")
    return RawPart(name, url, datetime.now(UTC), resp.status, resp.media_type, resp.body)


REF = RawRef(SOURCE, "cutoff-calendars", {})


def fetch_cutoff_calendars(
    client: Fetcher, current: str, keep: Callable[[RawPart], object] | None = None
) -> RawObject:
    """The index page and the published calendar of every wanted year, one request each.
    `keep` is handed each payload as soon as it arrives, before its links are read (rule 3),
    so a later failed request still leaves the earlier payloads stored."""
    parts: list[RawPart] = []

    def got(part: RawPart) -> RawPart:
        if keep is not None:
            keep(part)
        parts.append(part)
        return part

    links = calendar_links(got(_get(client, "cutoff-calendars", CUTOFF_CALENDARS_URL)).body)
    for year in wanted_years(current):
        if year in links:
            got(_get(client, f"cutoff-calendar-{year}", links[year]))
    return RawObject(REF, tuple(parts))


def load_cutoffs(conn: Any, raw: RawObject) -> dict[str, int]:
    """Store the cutoffs of every calendar in `raw` whose regular session is stored. Parses
    every calendar before it writes any row. Commits."""
    cur = conn.cursor()
    counts = {
        "calendars": 0,
        "drafts": 0,
        "sessions_missing": 0,
        "cutoffs": 0,
        "cutoffs_written": 0,
    }
    parsed = []
    for part in raw.parts[1:]:
        year = int(part.name.rsplit("-", 1)[1])
        if is_draft(part.body):
            counts["drafts"] += 1
            continue
        parsed.append((year, part.url, parse_cutoffs(part.body, year)))
    for year, url, cutoffs in parsed:
        counts["calendars"] += 1
        start = year if year % 2 else year - 1
        cur.execute(
            "select s.id from core.sessions s join core.sessions b on b.id = s.parent_id"
            " where s.jurisdiction_id = %s and s.identifier = %s and s.kind = 'regular'"
            " and b.identifier = %s",
            (WA, str(year), biennium_identifier(f"{start}-{(start + 1) % 100:02d}")),
        )
        row = cur.fetchone()
        if row is None:
            counts["sessions_missing"] += 1
            continue
        for c in cutoffs:
            counts["cutoffs"] += 1
            counts["cutoffs_written"] += set_cutoff(
                cur, str(row[0]), c.kind, None, c.on, c.label, c.note, url
            )
    conn.commit()
    return counts


def run_cutoffs(
    conn: Any, client: Fetcher, store: RawStore, current: str, kind: RunKind = "backfill"
) -> dict[str, int]:
    """One logged run: fetch, storing each payload raw as it arrives (rule 3), then load. A
    backfill run, so it never counts as a live success for the adapter's health."""
    run_id = start_run(conn, SOURCE, WA, kind)
    try:
        raw = fetch_cutoff_calendars(
            client, current, lambda part: store_raw(conn, store, run_id, RawObject(REF, (part,)))
        )
        counts = load_cutoffs(conn, raw)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "cutoff-calendars", "error": str(e)}])
        raise
    finish_run(conn, run_id, "succeeded", counts, [])
    return counts


def main(argv: list[str]) -> int:
    from kestrel_ingest.adapters.wa_wslws.live import (
        _normalizer_url,
        _store,
        current_biennium,
        local_today,
    )
    from kestrel_ingest.db import connect
    from kestrel_ingest.http import PoliteClient, live_user_agent

    if argv:
        print("usage: python -m kestrel_ingest.adapters.wa_wslws.cutoffs", file=sys.stderr)
        return 2
    client = PoliteClient(live_user_agent())  # refuses to start without the rule 13 settings
    conn = connect(_normalizer_url())
    try:
        counts = run_cutoffs(
            conn, client, _store(), current_biennium(local_today(datetime.now(UTC)))
        )
    finally:
        conn.close()
    print(f"wa-wslws cutoffs: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
