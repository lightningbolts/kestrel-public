"""Parse the Hawaii Legislature's status reports and measure pages (K-145, decision 0173).

Two page kinds, both ASP.NET WebForms HTML from `data.capitol.hawaii.gov`:

* **The status report** (`endpoints.status_report`): one row per measure of a type with action
  this year: the measure and its version label ('SB99 SD1 HD1 CD1'), and its current status
  line: chamber, date, and text. The runner diffs these rows to find the measures that changed.
* **The measure page** (`endpoints.measure`): titles, introducers, the full status history
  (newest first), and the versions. Committee votes are inline in the history text, with every
  member named:

      The committee on AGR recommend that the measure be PASSED, UNAMENDED. The votes were as
      follows: 5 Ayes: Representative(s) Kahaloa, ...; Ayes with reservations: none; Noes: none;
      and 1 Excused: Representative(s) Ward.

  A floor vote names only the members who did not vote a plain aye: the Senate prints its aye
  count ('Ayes, 25; Aye(s) with reservations: none . 0 No(es): none.  0 Excused: none.'), the
  House prints none ('with Representative(s) Alcos voting aye with reservations; none voting no
  (0) and none excused (0)'). Every other member seated that day voted aye, so with a roster
  (`roster.Roster`, K-355, decision 0426) the vote gets one cast per seated member. Without one,
  or when the roster and the line disagree, a Senate floor vote keeps its counts and no casts
  and a House floor vote stays an action only.

Status lines are dated, not timed, in Hawaii time (rule 7). Ayes with reservations are ayes.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date

from kestrel_ingest.adapters.hi_capitol import endpoints
from kestrel_ingest.adapters.hi_capitol.roster import FloorLine, Roster
from kestrel_ingest.openstates.numbering import year_key_session
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "hi-capitol"
HI = "ocd-jurisdiction/country:us/state:hi/government"
TZ = "Pacific/Honolulu"

_CHAMBERS = {"H": "hi-lower", "S": "hi-upper"}  # 'D' (Data Systems) is no chamber
_CLASSIFICATION = {
    "HB": "bill",
    "SB": "bill",
    "HR": "resolution",
    "SR": "resolution",
    "HCR": "concurrent resolution",
    "SCR": "concurrent resolution",
}


class NotAMeasure(ValueError):
    """A page with no measure on it (a number that does not exist)."""


def clean(text: str) -> str:
    """Tags out, entities decoded, whitespace collapsed."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def _date(text: str) -> date:
    month, day, year = (int(p) for p in text.strip().split("/"))
    return date(year, month, day)


# --- the status report ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReportRow:
    measure_type: str  # 'HB'
    number: int
    label: str  # 'HB20 HD1 SD2': the measure and its current version
    chamber: str  # 'H', 'S' or 'D'
    status_on: str  # as printed: '3/10/2026'
    status: str

    @property
    def key(self) -> str:
        return f"{self.measure_type}{self.number}"

    @property
    def line(self) -> tuple[str, str, str, str]:
        """What the runner compares between two polls."""
        return (self.label, self.chamber, self.status_on, self.status)


_ROW_SPLIT = "GridViewReports_HyperLink1_"
_ROW_LINK = re.compile(
    r'^\d+"[^>]*href="[^"]*billtype=(?P<type>[A-Z]+)&amp;billnumber=(?P<num>\d+)[^"]*"[^>]*>'
    r"(?P<label>[^<]*)</a>"
)
_ROW_CHAMBER = re.compile(r'GridViewReports_Label3_\d+"><font size="1">(.*?)</font>', re.S)
_ROW_DATE = re.compile(r'GridViewReports_Label5_\d+"><u><font size="1">(.*?)</font>', re.S)
_ROW_STATUS = re.compile(r'GridViewReports_Label4_\d+"><font size="1">(.*?)</font>', re.S)
_ROW_COUNT = re.compile(r'id="LabelRowCount"><font[^>]*>(\d+) records? returned')


def parse_report(body: bytes) -> list[ReportRow]:
    """Every row of one status report. Raises ValueError when the page does not say how many
    rows it holds, or holds a different number: a cut-off or changed page must not look like
    measures that went quiet."""
    text = body.decode("utf-8", "replace")
    count = _ROW_COUNT.search(text)
    if count is None:
        if "records returned" not in text and "GridViewReports" not in text:
            raise ValueError("not a status report page")
        expected = 0
    else:
        expected = int(count[1])
    rows: list[ReportRow] = []
    for block in text.split(_ROW_SPLIT)[1:]:
        link = _ROW_LINK.match(block)
        if link is None:
            raise ValueError(f"unreadable report row: {block[:120]!r}")
        chamber, on, status = (
            _ROW_CHAMBER.search(block),
            _ROW_DATE.search(block),
            _ROW_STATUS.search(block),
        )
        rows.append(
            ReportRow(
                link["type"].upper(),
                int(link["num"]),
                clean(link["label"]),
                clean(chamber[1]) if chamber else "",
                clean(on[1]) if on else "",
                clean(status[1]) if status else "",
            )
        )
    if len(rows) != expected:
        raise ValueError(f"the report says {expected} records but holds {len(rows)}")
    return rows


# --- votes in the status text --------------------------------------------------------------------

# 'The committee(s) on  JDC recommend(s) that the measure be PASSED, WITH AMENDMENTS.'
_RECOMMEND = re.compile(
    r"^The (?:(?P<conf>Conference) [Cc]ommittee|committee(?:\(s\))? on\s+(?P<codes>[A-Z0-9/ ,]+?))"
    r" recommends?(?:\(s\))? that the measure be (?P<rec>[^.]+)\.",
)
# 'The votes in JDC were as follows:', 'The votes of the Senate Conference Managers were as
# follows:', or 'The votes were as follows:'
_VOTES_ARE = re.compile(r"The votes(?: in (?P<code>[A-Z0-9]+)| of the [^:]*?)? were as follows:")
_TALLY = re.compile(
    r"^\s*(?:and\s+)?(?P<n>\d+)?\s*(?P<label>Ayes? with reservations|Aye\(s\) with reservations"
    r"|Ayes|Aye\(s\)|Noes|No\(es\)|Excused)\s*:\s*(?P<names>.*?)\s*\.?\s*$",
    re.I,
)
_INITIAL = re.compile(r"^[A-Z]\.?$")
_TITLE = re.compile(r"^(?:Representative|Senator)\(s\)\s*")
# '... with Representative(s) Gedeon voting aye with reservations; Representative(s) Alcos,
# Garcia voting no (2) and Representative(s) Todd excused (1).' The motion is what comes first.
_HOUSE_FLOOR = re.compile(
    r"\s+with (?P<res>none|Representative\(s\) [^;]*?) voting aye with reservations;\s*"
    r"(?P<no>none|Representative\(s\) [^;]*?) voting no \((?P<n_no>\d+)\)\s+and\s+"
    r"(?P<exc>none|Representative\(s\) [^;]*?) excused \((?P<n_exc>\d+)\)"
)
_SENATE_FLOOR = re.compile(
    r"Ayes, (?P<aye>\d+); Aye\(s\) with reservations: (?P<res>.*?)\s*\.\s*"
    r"(?:Noes, (?P<nay1>\d+) \((?P<nay_names1>.*?)\)|(?P<nay2>\d+) No\(es\): (?P<nay_names2>.*?))"
    r"\.\s*(?:Excused, (?P<exc1>\d+) \((?P<exc_names1>.*?)\)"
    r"|(?P<exc2>\d+) Excused: (?P<exc_names2>.*?))\."
)


def names(text: str) -> list[str]:
    """'Representative(s) Tarnas, Kitagawa, Lee, M.' -> ['Tarnas', 'Kitagawa', 'Lee, M.']. An
    initial after a comma belongs to the name before it."""
    text = _TITLE.sub("", text.strip()).strip().rstrip(".").strip()
    if not text or text.lower() == "none":
        return []
    out: list[str] = []
    for part in (p.strip() for p in text.split(",")):
        if not part:
            continue
        if _INITIAL.match(part) and out:
            out[-1] = f"{out[-1]}, {part.rstrip('.')}."
        else:
            out.append(part)
    return out


@dataclass(frozen=True)
class Tally:
    ayes: list[str]
    reservations: list[str]
    noes: list[str]
    excused: list[str]
    counts: dict[str, int]


def tally(body: str) -> Tally | None:
    """One committee's vote: '5 Ayes: ...; Ayes with reservations: none; Noes: none; and 1
    Excused: ...'. None when a part is unreadable."""
    lists: dict[str, list[str]] = {"aye": [], "res": [], "nay": [], "excused": []}
    printed: dict[str, int] = {}
    for part in body.split(";"):
        if not part.strip():
            continue
        m = _TALLY.match(part)
        if m is None:
            return None
        label = m["label"].lower()
        kind = (
            "res"
            if "reservations" in label
            else "aye"
            if label.startswith("aye")
            else "nay"
            if label.startswith("no")
            else "excused"
        )
        lists[kind] = names(m["names"])
        if m["n"] is not None:
            printed[kind] = int(m["n"])
        elif not lists[kind]:
            printed[kind] = 0  # 'Noes: none' prints no number
    counts: dict[str, int] = {}
    if "aye" in printed:
        # The House counts ayes with reservations among its ayes ('7 Ayes: six names; Ayes with
        # reservations: one name'). A count that leaves them out has them added back.
        n = printed["aye"]
        if n == len(lists["aye"]) and lists["res"]:
            n += len(lists["res"])
        counts["aye"] = n
    for kind in ("nay", "excused"):
        if kind in printed:
            counts[kind] = printed[kind]
    return Tally(lists["aye"], lists["res"], lists["nay"], lists["excused"], counts)


def _vote_chamber(chamber: str) -> str | None:
    return _CHAMBERS.get(chamber)


def committee_votes(
    text: str, chamber: str, acted_on: date, key_prefix: str, occurrence: int
) -> list[VoteSnap]:
    """The committee votes one status line records: one per committee that voted."""
    rec = _RECOMMEND.match(text)
    chamber_id = _vote_chamber(chamber)
    if rec is None or chamber_id is None or "were as follows" not in text:
        return []
    if rec["conf"]:
        default_code = "CONF"
    else:
        codes = [c.strip() for c in re.split(r"[/,]", rec["codes"] or "") if c.strip()]
        default_code = "/".join(codes)
    motion = text[: rec.end()].strip()
    passed = rec["rec"].upper().startswith("PASSED")
    heads = list(_VOTES_ARE.finditer(text))
    out: list[VoteSnap] = []
    for i, head in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        found = tally(text[head.end() : end])
        if found is None:
            continue
        code = head["code"] or default_code
        casts = (
            *(CastSnap(name_raw=n, position="aye") for n in found.ayes + found.reservations),
            *(CastSnap(name_raw=n, position="nay") for n in found.noes),
            *(CastSnap(name_raw=n, position="excused") for n in found.excused),
        )
        out.append(
            VoteSnap(
                source_key=f"{key_prefix}:{acted_on.isoformat()}:{chamber}:{code}:{occurrence}",
                chamber_id=chamber_id,
                voted_on=acted_on,
                committee_ref=code,
                motion=motion if len(heads) == 1 else f"{motion} ({code})",
                motion_kind="committee",
                threshold="majority_committee",
                result="pass" if passed else None,
                reported_counts=found.counts,
                casts=casts,
            )
        )
    return out


def senate_floor_vote(
    text: str,
    chamber: str,
    acted_on: date,
    key_prefix: str,
    occurrence: int,
    roster: Roster | None = None,
) -> VoteSnap | None:
    """A Senate floor vote, with its printed counts. Only the reservations, the noes and the
    excused are named; with a roster that agrees, every other seated senator is an aye cast,
    else the vote has no casts (its counts are what the Senate published)."""
    if chamber != "S":
        return None
    m = _SENATE_FLOOR.search(text)
    if m is None:
        return None
    nay = int(m["nay1"] or m["nay2"])
    excused = int(m["exc1"] or m["exc2"])
    aye = int(m["aye"])
    motion = text[: m.start()].strip().rstrip(".").strip()
    counts = {"aye": aye, "nay": nay, "excused": excused}
    casts: tuple[CastSnap, ...] = ()
    if roster is not None:
        filled = roster.fill(
            FloorLine(
                "hi-upper",
                acted_on,
                tuple(names(m["res"])),
                tuple(names(m["nay_names1"] if m["nay1"] else m["nay_names2"])),
                tuple(names(m["exc_names1"] if m["exc1"] else m["exc_names2"])),
                nay,
                excused,
                aye,
            )
        )
        if filled is not None:
            casts = filled.casts
    return VoteSnap(
        source_key=f"{key_prefix}:{acted_on.isoformat()}:S:floor:{occurrence}",
        chamber_id="hi-upper",
        voted_on=acted_on,
        motion=motion,
        motion_kind="passage" if "Reading" in motion else "other",
        threshold="majority_elected",
        result="pass" if motion.startswith(("Passed", "Report adopted; Passed")) else None,
        reported_counts=counts,
        casts=casts,
    )


def house_floor_vote(
    text: str,
    chamber: str,
    acted_on: date,
    key_prefix: str,
    occurrence: int,
    roster: Roster | None,
) -> VoteSnap | None:
    """A House floor vote. The House prints no aye count: the ayes are the seated members the
    line does not name, so the vote is stored only when the roster gives every seat that day
    (`roster.Roster.fill`). Its aye count is that number; ayes with reservations are ayes."""
    if chamber != "H" or roster is None:
        return None
    m = _HOUSE_FLOOR.search(text)
    if m is None:
        return None
    filled = roster.fill(
        FloorLine(
            "hi-lower",
            acted_on,
            tuple(names(m["res"])),
            tuple(names(m["no"])),
            tuple(names(m["exc"])),
            int(m["n_no"]),
            int(m["n_exc"]),
        )
    )
    if filled is None:
        return None
    motion = text[: m.start()].strip().rstrip(".").strip()
    return VoteSnap(
        source_key=f"{key_prefix}:{acted_on.isoformat()}:H:floor:{occurrence}",
        chamber_id="hi-lower",
        voted_on=acted_on,
        motion=motion,
        motion_kind="passage" if "Reading" in motion else "other",
        threshold="majority_elected",
        result="pass" if motion.startswith(("Passed", "Report adopted", "Adopted")) else None,
        reported_counts=filled.counts,
        casts=filled.casts,
    )


# --- action classification -----------------------------------------------------------------------

_PATTERNS: tuple[tuple[str, tuple[ActionClass, ...]], ...] = (
    (r"^Pending introduction", ("filing",)),
    (r"^Introduced(,| and)? (and )?Pass(ed)? First Reading", ("introduction", "reading-1")),
    (r"^Introduced\b", ("introduction",)),
    (r"^Pass(ed)? First Reading", ("reading-1",)),
    (r"^Received from (House|Senate)", ("receipt",)),
    (r"^(Re-)?Referred to ", ("referral-committee",)),
    (r"recommends?(\(s\))? that the measure be PASSED", ("committee-passage-favorable",)),
    (r"deferred the measure|recommends?(\(s\))? that the measure be deferred", ("deferral",)),
    (r"Passed Second Reading", ("reading-2",)),
    (r"Passed Third Reading", ("reading-3", "passage")),
    (r"Passed Final Reading", ("passage",)),
    (r"^(Resolution|Report and Resolution) adopted|^Adopted\b", ("passage",)),
    (r"\bagrees? (with|to) (House|Senate) amendments", ("concurrence",)),
    (r"^(Enrolled|Transmitted) to Governor", ("executive-receipt",)),
    (r"^Vetoed\b", ("executive-veto",)),
    (r"^Act \d+,? .*without (the Governor's )?signature", ("became-law",)),
    (r"^Act \d+\b", ("executive-signature",)),
)
_CLASSES = tuple((re.compile(p, re.I), c) for p, c in _PATTERNS)


def classify(text: str) -> tuple[ActionClass, ...]:
    for pattern, classes in _CLASSES:
        if pattern.search(text):
            return classes
    return ()


_COMMITTEE_LINE = re.compile(r"^The committee(?:\(s\))? on\s+([A-Z0-9]+) (?:recommend|deferred)")


def _actor(text: str, chamber: str) -> str:
    if chamber not in _CHAMBERS:
        return "other"
    if text.startswith("The committee") or text.startswith("The Conference"):
        return "committee"
    return "chamber"


# --- the measure page ----------------------------------------------------------------------------


def _label(page: str, name: str) -> str:
    m = re.search(rf'id="MainContent_ListView1_{name}Label_0">(.*?)</span>', page, re.S)
    return clean(m[1]) if m else ""


_STATUS_ROW = re.compile(
    r'<td class="date-label"><font color="Black">(?P<on>.*?)</font></td>'
    r'<td align="center"><font color="Black">(?P<chamber>.*?)</font></td>'
    r'<td><font color="Black">(?P<text>.*?)</font></td>',
    re.S,
)
_VERSION = re.compile(
    r'id="MainContent_RepeaterVersions_VersionsLink_\d+"[^>]*href="(?P<href>[^"]+)"[^>]*>'
    r"(?P<name>[^<]+)</a>"
)
_HEADER = re.compile(r'id="MainContent_LinkButtonMeasure"[^>]*>(?P<label>[^<]+)</a>')


def introducers(text: str) -> list[str]:
    """'ELEFANTE, AQUINO, LEE, C., Fukunaga' -> names, a parenthetical note dropped."""
    return names(re.sub(r"\([^)]*\)", "", text))


def parse_measure(
    body: bytes, measure_type: str, number: int, year: int, roster: Roster | None = None
) -> BillSnapshot:
    """One measure page read in the session `year`. A bill (HB, SB) is keyed by the
    Legislature's two-year term ('2025-2026'), which numbers it across both years, and a
    resolution by its year, which numbers resolutions (decision 0389). `roster` gives floor
    votes their ayes (K-355)."""
    page = body.decode("utf-8", "replace")
    header = _HEADER.search(page)
    if header is None:
        raise NotAMeasure(f"{measure_type}{number}: no measure on the page")
    shown = clean(header["label"]).split(" ")[0]
    if shown != f"{measure_type}{number}":
        raise NotAMeasure(f"{measure_type}{number}: the page shows {shown}")
    chamber_id = endpoints.MEASURE_TYPES[measure_type]
    key_prefix = f"{SOURCE}:{year}:{measure_type}{number}"

    rows = [
        (_date(clean(m["on"])), clean(m["chamber"]).upper(), clean(m["text"]))
        for m in _STATUS_ROW.finditer(page)
    ]
    rows.reverse()  # the page lists the newest first
    actions: list[ActionSnap] = []
    votes: list[VoteSnap] = []
    seen: Counter[tuple[date, str, str]] = Counter()
    for acted_on, chamber, text in rows:
        seen[(acted_on, chamber, text)] += 1
        occurrence = seen[(acted_on, chamber, text)]
        committee = _COMMITTEE_LINE.match(text)
        actions.append(
            ActionSnap(
                acted_on=acted_on,
                chamber_id=_CHAMBERS.get(chamber),
                actor=_actor(text, chamber),  # type: ignore[arg-type]
                description=text,
                classification=classify(text),
                committee_ref=committee[1] if committee and chamber in _CHAMBERS else None,
            )
        )
        recorded = committee_votes(text, chamber, acted_on, key_prefix, occurrence)
        floor = senate_floor_vote(
            text, chamber, acted_on, key_prefix, occurrence, roster
        ) or house_floor_vote(text, chamber, acted_on, key_prefix, occurrence, roster)
        if floor is not None:
            recorded.append(floor)
        votes.extend(v.model_copy(update={"day_seq": len(actions)}) for v in recorded)

    introduced_on = next(
        (a.acted_on for a in actions if "introduction" in a.classification),
        actions[0].acted_on if actions else None,
    )
    sponsors = tuple(
        SponsorSnap(
            name_raw=name,
            kind="primary" if i == 0 else "cosponsor",
            ordinal=i + 1,
            chamber_id=chamber_id,
        )
        for i, name in enumerate(introducers(_label(page, "introducer")))
    )
    versions = tuple(
        VersionSnap(
            source_version_key=v["name"].strip(),
            version_label=v["name"].strip().replace("_", " "),
            url=endpoints.HOST + html.unescape(v["href"]),
            media_type="text/html",
        )
        for v in _VERSION.finditer(page)
    )
    title = _label(page, "measure_title")
    report_title = _label(page, "report_title")
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{year}/{measure_type} {number}",
        jurisdiction_id=HI,
        session_identifier=year_key_session("hi", year, measure_type),
        bill_type=measure_type,
        base_number=number,
        identifier=f"{measure_type} {number}",
        origin_chamber_id=chamber_id,
        title=title or report_title or f"{measure_type} {number}",
        description=_label(page, "description") or None,
        classification=(_CLASSIFICATION[measure_type],),
        subjects=tuple(s.strip() for s in report_title.split(";") if s.strip()),
        introduced_on=introduced_on,
        actions=tuple(actions),
        versions=versions,
        sponsors=sponsors,
        votes=tuple(votes),
        simple_resolution=measure_type in ("HR", "SR"),
    )


def floor_lines(snap: BillSnapshot) -> list[tuple[str, date, str]]:
    """Each floor vote line in the bill's history, as (chamber, date, motion): the lines a floor
    vote is read from, whether or not the roster gave it casts (K-355, for the reload's count)."""
    out: list[tuple[str, date, str]] = []
    for a in snap.actions:
        pattern = {"hi-upper": _SENATE_FLOOR, "hi-lower": _HOUSE_FLOOR}.get(a.chamber_id or "")
        m = pattern.search(a.description) if pattern is not None else None
        if m is not None and a.acted_on is not None:
            motion = a.description[: m.start()].strip().rstrip(".").strip()
            out.append((a.chamber_id or "", a.acted_on, motion))
    return out
