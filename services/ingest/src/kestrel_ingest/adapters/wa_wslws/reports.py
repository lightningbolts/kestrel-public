"""Washington committee report signatures from bill reports (K-15, spec section 15, rule 9).

When a Washington committee reports a bill, the members sign a majority report and any
minority reports. The House and Senate bill reports print them:

    HOUSE COMMITTEE ON COMMUNITY SAFETY
    Majority Report: Do pass. Signed by 6 members: Representatives Goodman, Chair;
    Simmons, Vice Chair; Davis, Farivar, Fosse and Obras.
    Minority Report: Do not pass. Signed by 3 members: Representatives Graham, ...

A signature is stored as a signature (do_pass, do_not_pass, without_recommendation, refer),
never as an aye or a nay. One committee report is one core.votes row with record_kind
'committee_report'. The House prints a count per report, which becomes reported_counts; the
Senate prints none, so its reports have no counts to check.

Each "Reported by <acronym> <date>" document in WSLWS's Bill Reports class is one committee
report. A later document repeats the earlier committees' sections, so the loader takes only the
section of the committee the document names.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.wa_wslws import endpoints
from kestrel_ingest.adapters.wa_wslws.adapter import Fetcher, FetchFailed
from kestrel_ingest.adapters.wa_wslws.history import LOWER, UPPER
from kestrel_ingest.adapters.wa_wslws.parse import SOURCE, TZ, biennium_identifier, current_biennium
from kestrel_ingest.identity import WA, parse_wa_bill_id
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import link_casts, link_signer_names, write_report_vote
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runs import RunKind, finish_run, start_run, store_raw
from kestrel_ingest.snapshot import CastSnap, SignaturePosition, VoteSnap

_NS = {"w": endpoints.NS}
CHAMBER = {"HOUSE": LOWER, "SENATE": UPPER}

_SECTION = re.compile(r"\b(HOUSE|SENATE) COMMITTEE ON ([A-Z0-9 ,&'.\-]+?) (?=Majority Report:)")
_REPORT = re.compile(
    r"(Majority|Minority) Report: (.+?)\. Signed by (.+?)"
    r"(?= Minority Report:| Staff:| (?:HOUSE|SENATE) COMMITTEE ON |$)"
)
_COUNT = re.compile(r"^(\d+) members?: ")
_CHAMBER_WORD = re.compile(r"^(Representatives?|Senators?) ")
_INITIAL = re.compile(r"^[A-Z]\.$")
_TITLE = re.compile(r"\b(Chair|Member|Operating|Capital|Finance|Ranking)\b")
_REPORTED_BY = re.compile(r"^Reported by (\S+) (\d\d)-(\d\d)-(\d\d)$")

TITLE_ROLE = (
    ("Assistant Ranking", "assistant_ranking"),
    ("Ranking", "ranking"),
    ("Vice Chair", "vice_chair"),
    ("Chair", "chair"),
)


@dataclass(frozen=True)
class Signer:
    name: str  # as printed, the short form roll calls use: 'Wilson, C.'
    title: str | None  # 'Vice Chair, Operating'

    @property
    def role(self) -> str | None:
        for words, role in TITLE_ROLE:
            if self.title and words in self.title:
                return role
        return None


@dataclass(frozen=True)
class Report:
    majority: bool
    motion: str
    position: SignaturePosition
    printed_count: int | None
    signers: tuple[Signer, ...]


@dataclass(frozen=True)
class Section:
    chamber_id: str
    committee: str  # as printed, upper case: 'WAYS & MEANS'
    reports: tuple[Report, ...]


def text_of(page: bytes) -> str:
    """The report's visible text on one line."""
    s = page.decode("utf-8", errors="replace")
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return " ".join(s.replace("\xa0", " ").split())


def position_of(motion: str) -> SignaturePosition | None:
    """The report's recommendation: the first of do pass, do not pass, and without
    recommendation in the text ("... do pass and do not pass the substitute bill by Committee
    on X" is a do-pass report). A report that only refers the bill is 'refer'."""
    m = motion.lower()
    phrases: tuple[tuple[str, SignaturePosition], ...] = (
        ("do pass", "do_pass"),
        ("do not pass", "do_not_pass"),
        ("without recommendation", "without_recommendation"),
    )
    found = [(m.find(words), position) for words, position in phrases if words in m]
    if found:
        return min(found)[1]
    return "refer" if "refer" in m else None


def parse_signers(text: str) -> tuple[int | None, tuple[Signer, ...]]:
    """'6 members: Representatives Goodman, Chair; Simmons, Vice Chair; Davis and Obras.'"""
    text = text.strip()
    if text.endswith("."):
        text = text[:-1]  # 'Wilson, C..' keeps the initial's own period
    count = None
    m = _COUNT.match(text)
    if m:
        count = int(m[1])
        text = text[m.end() :]
    text = _CHAMBER_WORD.sub("", text)
    signers: list[list[str]] = []  # [name, title parts...]
    for segment in text.split("; "):
        tokens = [t.strip() for t in re.split(r", | and ", segment) if t.strip()]
        for tok in tokens:
            if _INITIAL.match(tok) and signers:
                signers[-1][0] = f"{signers[-1][0]}, {tok}"
            elif _TITLE.search(tok) and signers:
                signers[-1].append(tok)
            else:
                signers.append([tok])
    return count, tuple(Signer(s[0], ", ".join(s[1:]) or None) for s in signers)


def parse_sections(page: bytes) -> list[Section]:
    text = text_of(page)
    starts = list(_SECTION.finditer(text))
    out = []
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        body = text[m.end() : end]
        staff = body.find(" Staff:")
        if staff >= 0:
            body = body[: staff + 1] + "Staff:"
        reports = []
        for r in _REPORT.finditer(body):
            position = position_of(r[2])
            if position is None:
                raise ValueError(f"unknown committee report: {r[2]!r}")
            count, signers = parse_signers(r[3])
            reports.append(Report(r[1] == "Majority", r[2].strip(), position, count, signers))
        out.append(Section(CHAMBER[m[1]], m[2].strip(), tuple(reports)))
    return out


def report_vote(section: Section, biennium: str, doc_name: str, reported_on: date) -> VoteSnap:
    """One committee report as a vote of record_kind 'committee_report'."""
    casts = tuple(
        CastSnap(name_raw=s.name, position=r.position) for r in section.reports for s in r.signers
    )
    counts: Counter[str] = Counter()
    printed = all(r.printed_count is not None for r in section.reports)
    for r in section.reports:
        counts[r.position] += r.printed_count or 0
    majority = next((r for r in section.reports if r.majority), None)
    return VoteSnap(
        source_key=f"{SOURCE}:report:{biennium}:{doc_name}",
        chamber_id=section.chamber_id,
        voted_on=reported_on,
        motion=f"Majority report: {majority.motion}." if majority else "Committee report",
        motion_kind="committee",
        direction=1,
        threshold="majority_committee",
        record_kind="committee_report",
        result="pass" if majority else None,
        reported_counts=dict(counts) if printed and section.reports else {},
        casts=casts,
    )


@dataclass(frozen=True)
class ReportDoc:
    name: str  # '1710 HBR APP 26'
    bill_id: str  # 'HB 1710'
    acronym: str  # 'APP'
    reported_on: date
    url: str


def reported_docs(listing: bytes) -> list[ReportDoc]:
    """The "Reported by" documents in a Bill Reports listing."""
    out = []
    for el in ET.fromstring(listing).findall("w:LegislativeDocument", _NS):
        m = _REPORTED_BY.match((el.findtext("w:Description", "", _NS) or "").strip())
        if not m:
            continue
        out.append(
            ReportDoc(
                name=(el.findtext("w:Name", "", _NS) or "").strip(),
                bill_id=(el.findtext("w:BillId", "", _NS) or "").strip(),
                acronym=m[1],
                reported_on=date(2000 + int(m[4]), int(m[2]), int(m[3])),
                url=endpoints.https((el.findtext("w:HtmUrl", "", _NS) or "").strip()),
            )
        )
    return out


# --- fetch and load ------------------------------------------------------------------------


def _get(client: Fetcher, name: str, url: str) -> RawPart:
    resp = client.get(url)
    if resp.status != 200:
        raise FetchFailed(f"{url}: HTTP {resp.status}")
    return RawPart(name, url, datetime.now(UTC), resp.status, resp.media_type, resp.body)


def fetch_reports(client: Fetcher, biennium: str, number: int) -> RawObject:
    listing = _get(client, "listing", endpoints.bill_reports(biennium, number))
    parts = [listing] + [_get(client, d.name, d.url) for d in reported_docs(listing.body)]
    return RawObject(
        RawRef(SOURCE, f"{biennium}/{number}/reports", {"biennium": biennium, "number": number}),
        tuple(parts),
    )


def _section_for(cur: Any, sections: list[Section], doc: ReportDoc) -> Section | None:
    """The section of the committee the document names: by the committee's acronym in
    core.committees, else the last section (the newest report comes last)."""
    if not sections:
        return None
    for s in sections:
        cur.execute(
            "select 1 from core.committees where chamber_id = %s and short_name = %s"
            " and upper(name) = %s",
            (s.chamber_id, doc.acronym, s.committee),
        )
        if cur.fetchone():
            return s
    return sections[-1]


def load_reports(conn: Any, raw: RawObject, raw_ids: dict[str, int], run_id: int) -> dict[str, int]:
    """Write each committee report as a vote with its signatures. Commits. Writes no events:
    the floor roll calls carry the vote alerts."""
    biennium = str(raw.ref.params["biennium"])
    parts = {p.name: p.body for p in raw.parts}
    cur = conn.cursor()
    counts = {"reports": 0, "signatures": 0, "reports_unmatched": 0}
    for doc in reported_docs(parts["listing"]):
        page = parts.get(doc.name)
        if page is None:
            continue
        section = _section_for(cur, parse_sections(page), doc)
        bill = parse_wa_bill_id(doc.bill_id)
        cur.execute(
            "select b.id, b.session_id from core.bills b join core.sessions s on s.id ="
            " b.session_id where b.jurisdiction_id = %s and s.identifier = %s"
            " and b.bill_type = %s and b.base_number = %s",
            (WA, biennium_identifier(biennium), bill.bill_type, bill.base_number),
        )
        row = cur.fetchone()
        if section is None or row is None:
            counts["reports_unmatched"] += 1
            continue
        bill_id, session_id = row
        vote = report_vote(section, biennium, doc.name, doc.reported_on)
        cur.execute(
            "select id from core.committees where chamber_id = %s and short_name = %s",
            (section.chamber_id, doc.acronym),
        )
        crow = cur.fetchone()
        committee_id = crow[0] if crow else None
        match = (
            None
            if not vote.reported_counts
            else all(
                sum(1 for c in vote.casts if c.position == p) == n
                for p, n in vote.reported_counts.items()
            )
        )
        vote_id = write_report_vote(
            cur, vote, session_id, bill_id, committee_id, match, raw_ids.get(doc.name), run_id
        )
        link_signer_names(cur, vote_id, vote.chamber_id, vote.voted_on)
        link_casts(cur, SOURCE, [vote_id])
        if committee_id is not None:
            _titles(cur, committee_id, session_id, vote_id, section)
        counts["reports"] += 1
        counts["signatures"] += len(vote.casts)
    conn.commit()
    return counts


def _titles(cur: Any, committee_id: Any, session_id: Any, vote_id: Any, s: Section) -> None:
    """Chair, vice chair, and ranking titles printed with the signatures become committee
    roles for the session."""
    for r in s.reports:
        for signer in r.signers:
            if signer.role is None:
                continue
            cur.execute(
                "insert into core.committee_members (committee_id, person_id, session_id, role)"
                " select %s, c.person_id, %s, %s from core.vote_casts c"
                " where c.vote_id = %s and c.name_raw = %s and c.person_id is not null"
                " on conflict do nothing",
                (committee_id, session_id, signer.role, vote_id, signer.name),
            )


def run_reports(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    numbers: list[int],
    biennium: str | None = None,
    kind: RunKind = "live",
) -> dict[str, int]:
    """One logged run over these bills: fetch, store raw first (rule 3), then load."""
    biennium = biennium or current_biennium(datetime.now(ZoneInfo(TZ)).date())  # K-685
    run_id = start_run(conn, SOURCE, WA, kind)
    totals: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    for number in numbers:
        try:
            raw = fetch_reports(client, biennium, number)
            raw_ids = store_raw(conn, store, run_id, raw)
            totals.update(load_reports(conn, raw, raw_ids, run_id))
        except Exception as e:
            conn.rollback()
            errors.append({"ref": f"{biennium}/{number}/reports", "error": str(e)})
    finish_run(conn, run_id, "partial" if errors else "succeeded", dict(totals), errors)
    return dict(totals)


def reported_bills(conn: Any, biennium: str) -> list[int]:
    """The biennium's bill numbers with a committee report action: the bills a committee
    report exists for."""
    cur = conn.cursor()
    cur.execute(
        "select distinct b.base_number from core.bill_actions a"
        " join core.bills b on b.id = a.bill_id join core.sessions s on s.id = b.session_id"
        " where b.jurisdiction_id = %s and s.identifier = %s and a.removed_at is null"
        " and a.classification && %s order by 1",
        (WA, biennium_identifier(biennium), ["committee-passage", "committee-failure"]),
    )
    rows = [int(r[0]) for r in cur.fetchall()]
    conn.commit()
    return rows


def main(argv: list[str]) -> int:
    """`python -m kestrel_ingest.adapters.wa_wslws.reports --biennium <yyyy-yy>`: read every
    committee report of a biennium the daily run never read (its reports are queued only for
    the 3 days after the action), as one backfill run. Writes no events (rule 5)."""
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast.live import normalizer_url, raw_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.adapters.wa_wslws.reports")
    parser.add_argument("--biennium", required=True, help="WSLWS biennium, yyyy-yy")
    args = parser.parse_args(argv)
    agent = live_user_agent()
    conn = connect(normalizer_url())
    try:
        numbers = reported_bills(conn, args.biennium)
        print(f"{SOURCE}: {len(numbers)} bills with committee reports in {args.biennium}")
        totals = run_reports(
            conn, PoliteClient(agent), raw_store(), numbers, args.biennium, kind="backfill"
        )
    finally:
        conn.close()
    print(f"{SOURCE} reports {args.biennium}: {totals}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
