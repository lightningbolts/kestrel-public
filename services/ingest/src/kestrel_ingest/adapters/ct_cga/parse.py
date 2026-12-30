"""Parse the Connecticut General Assembly's FTP files (K-146, decision 0259).

The CGA publishes its bill database on anonymous FTP at `ftp.cga.ct.gov`, rewritten on the hour:

* `/pub/data/bill_info.csv`: one row per bill of the current session (`HB05467`), with its title,
  statement of purpose and the session year.
* `/pub/data/bill_history.csv`: one row per action: `act_desc`, `act_date` (a date at midnight;
  the source keeps no time of day), two qualifiers and `sort_order`. The rows carry no chamber.
* `/pub/data/committee.csv`: committee codes and names. `introducer.csv` and
  `LegislatorDatabase.csv`: who introduced and cosponsored each bill, by district or committee.
* `/<year>/tob/{h,s}/pdf/`: one PDF per bill text (`2026HB-05467-R01-HB.PDF`).
* `/<year>/vote/{h,s}/pdf/`: one PDF per roll call (`2026HV-00093-R00HB05467-HV.PDF`).
* `/<year>/fn/pdf/`: one PDF per Office of Fiscal Analysis fiscal note
  (`2025HB-05002-R000222-FN.pdf`, the note on File No. 222; `2025HB-05001-R01-FN.pdf`, on the
  R01 text). Linked, not read (K-478, decision 0530, `fiscal_links`).

Open States reads the same files for Connecticut and stays the backstop (decision 0014). An
action's identity is a hash of its date, chamber and text (rule 8), so this parser builds each
action's text and chamber the way the Open States scraper's output shows them: the committee's
name after a referral ("REF. TO JOINT COMM. ON Judiciary"), the first qualifier after any other
action, and the chamber carried from the bill's origin and switched after each chamber's
passage. Both sources then give one action one hash, and the primary takes the secondary's rows
over with no second alert. The action classes are this adapter's own patterns (rule 22).
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from pypdf import PdfReader

from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    FiscalLinkSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "ct-cga"
# The roll calls go under their own source name, as the Congress roll calls do (`us-votes`): a
# bill snapshot carries no votes, and committing one must not remove the roll calls its source
# wrote (`commit_bill_votes`).
VOTES_SOURCE = "ct-cga-votes"
CT = "ocd-jurisdiction/country:us/state:ct/government"
TZ = "America/New_York"
HOST = "ftp.cga.ct.gov"
DATA_FILES = (
    "bill_info.csv",
    "bill_history.csv",
    "committee.csv",
    "introducer.csv",
    "LegislatorDatabase.csv",
)
LISTINGS = ("vote-h", "vote-s", "tob-h", "tob-s", "fn")
FN_LISTING = "fn"  # the fiscal note folder (K-478)
CHAMBER = {"H": "ct-lower", "S": "ct-upper"}
SponsorKind = Literal["primary", "cosponsor"]

# The columns each file must still have; a change in shape stops the run (no bad rows).
COLUMNS = {
    "bill_info.csv": {"bill_num", "sess_year", "bill_title", "stmt_purp"},
    "bill_history.csv": {"sess_year", "bill_num", "act_desc", "act_date", "qual1", "qual2"},
    "committee.csv": {"comm_code", "comm_name"},
    "introducer.csv": {"bill_num", "sess_year", "intro_code", "intro_type", "sort_order"},
    "LegislatorDatabase.csv": {
        "dist",
        "office code",
        "first name",
        "last name",
        "suffix",
        "commonly used name",
    },
}


def data_url(name: str) -> str:
    return f"ftp://{HOST}/pub/data/{name}"


def listing_url(year: int, kind: str) -> str:
    """`vote-h` -> the House roll call folder; `tob-s` -> the Senate bill text folder; `fn` ->
    the fiscal note folder."""
    if kind == FN_LISTING:
        return f"ftp://{HOST}/{year}/fn/pdf"
    folder, chamber = kind.split("-")
    return f"ftp://{HOST}/{year}/{folder}/{chamber}/pdf"


class ShapeChanged(ValueError):
    """A file no longer has the columns this parser reads."""


def read_csv(name: str, body: bytes) -> list[dict[str, str]]:
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = body.decode("cp1252")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    missing = COLUMNS[name] - set(reader.fieldnames or ())
    if missing:
        raise ShapeChanged(f"{name} lacks {sorted(missing)}")
    return [{k: (v or "") for k, v in row.items() if k is not None} for row in reader]


# --- bills -------------------------------------------------------------------------------------

_BILL = re.compile(r"^(HB|SB|HJ|SJ|HR|SR)(\d{5})$")


@dataclass(frozen=True)
class BillId:
    bill_type: str  # 'HB'
    base_number: int

    @property
    def identifier(self) -> str:
        return f"{self.bill_type} {self.base_number}"

    @property
    def origin(self) -> str:
        return CHAMBER[self.bill_type[0]]

    @property
    def code(self) -> str:  # the CGA's own form: 'HB05467'
        return f"{self.bill_type}{self.base_number:05d}"


def parse_bill_num(raw: str) -> BillId | None:
    m = _BILL.match(raw.strip().upper())
    return None if m is None else BillId(m[1], int(m[2]))


def _day(raw: str) -> date:
    return datetime.strptime(raw.strip()[:10], "%Y-%m-%d").date()


def committee_names(rows: list[dict[str, str]]) -> dict[str, str]:
    """Code -> name without the trailing word "Committee", as the referrals print it."""
    return {
        r["comm_code"].strip(): re.sub(r" Committee$", "", r["comm_name"].strip())
        for r in rows
        if r["comm_code"].strip()
    }


def description(row: dict[str, str], session: str, committees: dict[str, str]) -> str:
    """The action's text: the source's words, then the committee's name after a referral or
    the first qualifier after anything else (`FILE NO. 332`, `PUBLIC ACT 26-135`)."""
    text = row["act_desc"].strip()
    qual1, qual2 = row["qual1"].strip(), row["qual2"].strip()
    if re.search(r"COMM(ITTEE|\.) ON$", text):
        text = f"{text} {committees.get(qual1, qual1)}"
    elif qual1:
        if session in qual1:
            text += f" ({qual1}"
            if qual2:
                text += f" {qual2})"
        else:
            text += f" {qual1}"
    m = re.search(r"REFERRED TO OLR, OFA (.*)", text)
    if m:
        text = (
            "REFERRED TO Office of Legislative Research AND Office of Fiscal Analysis " + m.group(1)
        )
    return text


# (pattern, classes, actor). The first match wins; an action no pattern names has no class.
_RULES: tuple[tuple[str, tuple[ActionClass, ...], str], ...] = (
    (r"^LINE ITEM VETOED", ("executive-veto-line-item",), "executive"),
    (r"^VETOED", ("executive-veto",), "executive"),
    (r"^SIGNED BY (THE )?GOVERNOR", ("executive-signature",), "executive"),
    (r"TRANSMITTED BY SECRETARY OF THE STATE TO GOVERNOR", ("executive-receipt",), "executive"),
    (r"TRANSMITTED TO THE GOVERNOR|TRANSMITTAL TO THE GOV", ("executive-receipt",), "chamber"),
    (r"\bREJ(\.|ECTED)\b.*AMEND", ("amendment-failure",), "chamber"),
    (r"\bADOPTED\b.*AMEND", ("amendment-passage",), "chamber"),
    (r"AMENDMENT WITHDRAWN", ("amendment-withdrawal",), "chamber"),
    (r"^(HOUSE|SENATE|SEN\.) PASSED|^ADOPTED, (HOUSE|SENATE)", ("passage",), "chamber"),
    (
        r"^(JOINT|HOUSE|SENATE) FAVORABLE CHANGE OF REF|^JOINT FAVORABLE SUBSTITUTE CHANGE",
        ("committee-passage-favorable", "referral-committee"),
        "committee",
    ),
    (
        r"^(JOINT|HOUSE|SENATE) FAVORABLE|^FAV\. RPT\. HOUSE COMM",
        ("committee-passage-favorable",),
        "committee",
    ),
    (
        r"^FAV\. CHG\. OF REF|^CHG\. REF\.|^CHANGE OF REFERENCE",
        ("referral-committee",),
        "committee",
    ),
    (
        r"^REF\. (TO|BY)|^IMMEDIATE TRANSMITTAL TO COMM|^SEN\. RECOMMITTED",
        ("referral-committee",),
        "chamber",
    ),
    (r"^FAV\. RPT\., TAB", ("receipt",), "chamber"),
    (r"^SENATE RECONSIDERED|^HOUSE RECONSIDERED", ("reconsideration",), "chamber"),
)
_CLASSES = tuple((re.compile(p, re.I), c, a) for p, c, a in _RULES)


def classify(text: str) -> tuple[tuple[ActionClass, ...], str]:
    for pattern, classes, actor in _CLASSES:
        if pattern.search(text):
            return classes, actor
    return (), "chamber"


def _switch(text: str, chamber: str) -> str:
    """The chamber the next action belongs to: the other one after a chamber's passage."""
    if "TRANS.TO HOUSE" in text or "SENATE PASSED" in text or "SEN. PASSED" in text:
        return "ct-lower"
    if "TRANSMITTED TO SENATE" in text or "HOUSE PASSED" in text:
        return "ct-upper"
    return chamber


def actions(
    bill: BillId, rows: list[dict[str, str]], session: str, committees: dict[str, str]
) -> tuple[ActionSnap, ...]:
    """The bill's actions in date order (ties in the source's `sort_order`), each with the
    chamber it was taken in: the origin until a chamber passes the bill, then the other."""
    ordered = sorted(rows, key=lambda r: (_day(r["act_date"]), _sort(r.get("sort_order", ""))))
    chamber = bill.origin
    out = []
    for row in ordered:
        text = description(row, session, committees)
        classes, actor = classify(text)
        out.append(
            ActionSnap(
                acted_on=_day(row["act_date"]),
                chamber_id=chamber,
                actor=actor,  # type: ignore[arg-type]
                description=text,
                classification=classes,
            )
        )
        chamber = _switch(text, chamber)
    return tuple(out)


def _sort(raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        return 0


@dataclass(frozen=True)
class Member:
    code: str  # the introducer code: '016' (House district 16) or 'S03' (Senate district 3)
    name: str
    chamber_id: str


def members(rows: list[dict[str, str]]) -> dict[str, Member]:
    out: dict[str, Member] = {}
    for r in rows:
        office = r["office code"].strip().upper()
        dist = r["dist"].strip()
        if office not in CHAMBER or not dist.isdigit():
            continue
        first = r["commonly used name"].strip() or r["first name"].strip()
        name = " ".join(p for p in (first, r["last name"].strip(), r["suffix"].strip()) if p)
        code = f"{int(dist):03d}" if office == "H" else f"S{int(dist):02d}"
        out[code] = Member(code, name, CHAMBER[office])
    return out


def sponsors(
    rows: list[dict[str, str]], roster: dict[str, Member], committees: dict[str, str]
) -> tuple[SponsorSnap, ...]:
    """Introducers (`I`) as primary sponsors and cosponsors (`C`), in the source's order. A
    committee that introduced the bill is named as the committee."""
    out = []
    for ordinal, r in enumerate(sorted(rows, key=lambda r: _sort(r["sort_order"])), start=1):
        code = r["intro_code"].strip().upper()
        kind: SponsorKind = "primary" if r["intro_type"].strip().upper() == "I" else "cosponsor"
        member = roster.get(code)
        if member is not None:
            out.append(
                SponsorSnap(
                    name_raw=member.name,
                    kind=kind,
                    ordinal=ordinal,
                    source_member_id=code,
                    chamber_id=member.chamber_id,
                )
            )
        elif code == "GOV":  # a bill the Governor proposed
            out.append(SponsorSnap(name_raw="Governor", kind=kind, ordinal=ordinal))
        elif code in committees:
            name = committees[code]
            out.append(
                SponsorSnap(
                    name_raw=f"{name} Committee",
                    kind=kind,
                    ordinal=ordinal,
                )
            )
        else:  # a district code with no member on the roster (a vacancy): the code itself
            out.append(
                SponsorSnap(name_raw=code, kind=kind, ordinal=ordinal, source_member_id=code)
            )
    return tuple(out)


_TEXT = re.compile(r"/(\d{4})(HB|SB|HJ|SJ|HR|SR)-(\d{5})-(R\d\d)-\w+\.pdf$", re.I)


def text_versions(paths: list[str]) -> dict[str, list[VersionSnap]]:
    """Bill code -> its text versions from the `tob` folders. The key and label are the file's
    revision (`R01`) with an empty date (`R01|`), and the URL the PDF's, as Open States keys
    the same files, so the primary takes those rows over by URL (decision 0259)."""
    out: dict[str, list[VersionSnap]] = defaultdict(list)
    for path in paths:
        m = _TEXT.search(path)
        if m is None:
            continue
        code = f"{m[2].upper()}{m[3]}"
        out[code].append(
            VersionSnap(
                source_version_key=f"{m[4].upper()}|",
                version_label=m[4].upper(),
                url=f"ftp://{HOST}{path}",
                media_type="application/pdf",
            )
        )
    for versions in out.values():
        versions.sort(key=lambda v: v.source_version_key)
    return dict(out)


def classification(bill: BillId) -> tuple[str, ...]:
    if bill.bill_type in ("HJ", "SJ"):
        return ("joint resolution",)
    if bill.bill_type in ("HR", "SR"):
        return ("resolution",)
    return ("bill",)


_FN = re.compile(
    r"/(?P<name>(?P<year>\d{4})(?P<type>HB|SB|HJ|SJ|HR|SR)-(?P<num>\d{5})-(?P<rev>R\d\d)"
    r"(?P<file>\d{4})?-FN\.pdf)$",
    re.I,
)
WWW = "https://www.cga.ct.gov"


def fiscal_links(paths: list[str], year: str) -> dict[str, tuple[FiscalLinkSnap, ...]]:
    """Bill code -> the Office of Fiscal Analysis notes the `fn` listing names for `year`'s bills
    (K-478, decision 0530). A note on a file copy names its File No. ('R000222': R00, File No.
    222); one on a later text names that text's revision ('R01'), which is its version. Each is
    linked on www.cga.ct.gov (robots.txt allows `/<year>/FN/`), where a browser opens it, and
    keyed by its file name's stem ('2025HB-05002-R000222'). A file of another year (the CGA's
    `/2026/fn/pdf/` holds the 2025 files as of 2026-12-04) is left out."""
    out: dict[str, list[FiscalLinkSnap]] = defaultdict(list)
    for path in sorted(paths):
        m = _FN.search(path)
        if m is None or m["year"] != year:
            continue
        code = f"{m['type'].upper()}{m['num']}"
        rev = m["rev"].upper()
        title = f"Fiscal Note, File No. {int(m['file'])}" if m["file"] else f"Fiscal Note ({rev})"
        out[code].append(
            FiscalLinkSnap(
                source="ct-ofa",
                source_key=m["name"][: -len("-FN.pdf")].upper(),
                title=title,
                url=f"{WWW}/{year}/FN/PDF/{m['name']}",
                version_key=None if m["file"] else rev,
            )
        )
    return {code: tuple(links) for code, links in out.items()}


@dataclass(frozen=True)
class Files:
    """The parsed `/pub/data/` files of one hour, and the text listings."""

    info: list[dict[str, str]]
    history: list[dict[str, str]]
    committees: dict[str, str]
    introducers: list[dict[str, str]]
    roster: dict[str, Member]
    versions: dict[str, list[VersionSnap]]
    fiscal: dict[str, tuple[FiscalLinkSnap, ...]] = field(default_factory=dict)


def read_files(
    bodies: dict[str, bytes], text_paths: list[str], fn_paths: list[str] | None = None
) -> Files:
    info = read_csv("bill_info.csv", bodies["bill_info.csv"])
    year = max((r["sess_year"].strip() for r in info), default="")
    return Files(
        info=info,
        history=read_csv("bill_history.csv", bodies["bill_history.csv"]),
        committees=committee_names(read_csv("committee.csv", bodies["committee.csv"])),
        introducers=read_csv("introducer.csv", bodies["introducer.csv"]),
        roster=members(read_csv("LegislatorDatabase.csv", bodies["LegislatorDatabase.csv"])),
        versions=text_versions(text_paths),
        fiscal=fiscal_links(fn_paths or [], year),
    )


def snapshots(files: Files) -> list[BillSnapshot]:
    """Every bill in `bill_info.csv`, whole: its fields, actions, sponsors and text versions."""
    history: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in files.history:
        history[(row["sess_year"].strip(), row["bill_num"].strip().upper())].append(row)
    intro: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in files.introducers:
        intro[(row["sess_year"].strip(), row["bill_num"].strip().upper())].append(row)
    out = []
    for row in files.info:
        bill = parse_bill_num(row["bill_num"])
        session = row["sess_year"].strip()
        if bill is None or not session.isdigit():
            continue
        acts = actions(bill, history.get((session, bill.code), []), session, files.committees)
        out.append(
            BillSnapshot(
                source=SOURCE,
                source_key=f"{session}/{bill.code}",
                jurisdiction_id=CT,
                session_identifier=session,
                bill_type=bill.bill_type,
                base_number=bill.base_number,
                identifier=bill.identifier,
                origin_chamber_id=bill.origin,
                title=" ".join(row["bill_title"].split()) or bill.identifier,
                description=" ".join(row["stmt_purp"].split()) or None,
                classification=classification(bill),
                introduced_on=min((a.acted_on for a in acts), default=None),
                actions=acts,
                versions=tuple(files.versions.get(bill.code, ()))
                if session == _versions_year(files)
                else (),
                sponsors=sponsors(
                    intro.get((session, bill.code), []), files.roster, files.committees
                ),
                simple_resolution=bill.bill_type in ("HR", "SR"),
                fiscal_links=files.fiscal.get(bill.code, ())
                if session == _versions_year(files)
                else (),
            )
        )
    return out


def _versions_year(files: Files) -> str:
    """The text listings are read for the newest session in the files."""
    return max((r["sess_year"].strip() for r in files.info), default="")


def session_years(files: Files) -> list[str]:
    return sorted({r["sess_year"].strip() for r in files.info if r["sess_year"].strip().isdigit()})


# --- roll calls --------------------------------------------------------------------------------

_VOTE_FILE = re.compile(
    r"/(?P<year>\d{4})(?P<ch>[HS])V-(?P<num>\d{5})-(?P<rev>R\d\d)(?P<bill>[A-Z]{2}\d{5})-[HS]V\.PDF$",
    re.I,
)


@dataclass(frozen=True)
class VoteFile:
    path: str  # '/2026/vote/h/pdf/2026HV-00093-R00HB05467-HV.PDF'
    year: int
    chamber_id: str
    number: int
    bill: BillId

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def url(self) -> str:
        return f"ftp://{HOST}{self.path}"


def vote_file(path: str) -> VoteFile | None:
    m = _VOTE_FILE.search(path)
    if m is None:
        return None
    bill = parse_bill_num(m["bill"])
    if bill is None:
        return None
    return VoteFile(path, int(m["year"]), CHAMBER[m["ch"].upper()], int(m["num"]), bill)


@dataclass(frozen=True)
class RollCall:
    number: int
    voted_on: date
    voted_at: datetime | None
    label: str  # the line after the date: 'AS AMENDED', 'CONSENT CALENDAR', or ''
    counts: dict[str, int]  # 'voting', 'necessary', 'yea', 'nay', 'absent'
    casts: tuple[tuple[str, str], ...]  # (printed name, aye | nay | not_voting)


_COUNT_LINES = {
    "total number voting": "voting",
    "necessary for passage": "necessary",
    "necessary for adoption": "necessary",
    "those voting yea": "yea",
    "those voting nay": "nay",
    "those absent and not voting": "absent",
}
_MARK = {"Y": "aye", "N": "nay", "X": "not_voting"}  # rule 9: Yea is stored as aye
# The Senate marks a member absent and not voting with A, not X (decision 0427). A is a mark
# only before a district number, so a middle initial printed without its period is a name.
_SENATE_ABSENT = "A"


def pdf_text(body: bytes) -> str:
    reader = PdfReader(io.BytesIO(body))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def parse_roll_call(text: str, vf: VoteFile) -> RollCall:
    lines = [" ".join(line.split()) for line in text.splitlines()]
    head = re.search(r"Vote for (\S+) (?:Roll Call|Sequence) Number (\d+)", text, re.I)
    taken = re.search(r"Taken on (\d{1,2})/(\d{1,2})[ \t]*([^\n]*)", text)
    if head is None or taken is None:
        raise ValueError(f"{vf.name}: not a CGA roll call")
    named = re.match(r"([A-Z]{2})-(\d+)$", head[1].upper())
    bill = None if named is None else BillId(named[1], int(named[2]))
    if bill != vf.bill or int(head[2]) != vf.number:
        raise ValueError(f"{vf.name}: the PDF names {head[1]} number {head[2]}")
    voted_on = date(vf.year, int(taken[1]), int(taken[2]))
    clock = re.search(r"at (\d{1,2}):(\d{2}) ?([ap])\.?m\.?", text, re.I)
    voted_at = None
    if clock is not None:
        hour = int(clock[1]) % 12 + (12 if clock[3].lower() == "p" else 0)
        voted_at = datetime.combine(voted_on, time(hour, int(clock[2])), ZoneInfo(TZ))
    counts: dict[str, int] = {}
    for line in lines:
        m = re.match(r"^([A-Za-z ]+?)\s*\.{3,}\s*(\d+)$", line)
        if m:
            key = _COUNT_LINES.get(m[1].strip().lower())
            if key:
                counts[key] = int(m[2])
    if not {"yea", "nay", "absent"} <= counts.keys():
        raise ValueError(f"{vf.name}: no vote counts")
    body = text.split("roll call vote:", 1)[-1]
    return RollCall(
        number=vf.number,
        voted_on=voted_on,
        voted_at=voted_at,
        label=" ".join(taken[3].split()),
        counts=counts,
        casts=tuple(_casts(body)),
    )


def _casts(body: str) -> list[tuple[str, str]]:
    """Each mark (Y, N or X, and the Senate's A) and the name after it. A Senate name follows
    its district number, which is dropped."""
    out: list[tuple[str, str]] = []
    for line in body.splitlines():
        mark: str | None = None
        words: list[str] = []
        tokens = line.split()
        for i, token in enumerate(tokens):
            following = tokens[i + 1] if i + 1 < len(tokens) else ""
            absent = token == _SENATE_ABSENT and following.isdigit()
            if token in _MARK or absent:
                if mark is not None and words:
                    out.append((" ".join(words), _MARK[mark]))
                mark, words = ("X" if absent else token), []
            elif mark is not None:
                if not words and token.isdigit():
                    continue  # the Senate district
                words.append(token)
        if mark is not None and words:
            out.append((" ".join(words), _MARK[mark]))
    return out


def vote_snap(vf: VoteFile, rc: RollCall) -> VoteSnap:
    """The roll call as a VoteSnap. The PDF names no motion, only the bill's status line
    (`AS AMENDED`), so the motion kind is 'other' and the result comes from the counts: passed
    when the yeas reach the number the PDF says is necessary. Casts that do not add up to the
    printed counts are left out and the vote fails the count check (section 6)."""
    reported = {"aye": rc.counts["yea"], "nay": rc.counts["nay"], "not voting": rc.counts["absent"]}
    casts = tuple(CastSnap(name_raw=n, position=p, source_member_id=n) for n, p in rc.casts)  # type: ignore[arg-type]
    by = {p: sum(1 for _, q in rc.casts if q == p) for p in ("aye", "nay", "not_voting")}
    ok = (by["aye"], by["nay"], by["not_voting"]) == (
        rc.counts["yea"],
        rc.counts["nay"],
        rc.counts["absent"],
    )
    necessary = rc.counts.get("necessary")
    voting = rc.counts.get("voting", rc.counts["yea"] + rc.counts["nay"])
    threshold = "majority_voting" if necessary == voting // 2 + 1 else "other"
    chamber = "House" if vf.chamber_id == "ct-lower" else "Senate"
    motion = f"{chamber} roll call {rc.number}" + (f": {rc.label}" if rc.label else "")
    return VoteSnap(
        source_key=f"{vf.year}/{vf.name}",
        chamber_id=vf.chamber_id,
        voted_on=rc.voted_on,
        voted_at=rc.voted_at,
        motion=motion,
        motion_kind="other",
        threshold=threshold,  # type: ignore[arg-type]
        record_kind="roll_call",
        result=None if necessary is None else ("pass" if rc.counts["yea"] >= necessary else "fail"),
        reported_counts=reported,
        casts=casts if ok else (),
        count_failed=not ok,
    )
