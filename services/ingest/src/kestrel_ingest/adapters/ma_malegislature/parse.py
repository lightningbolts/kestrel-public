"""Massachusetts General Court roll calls (malegislature.gov, decision 0095).

* House: each roll call is a PDF, `/RollCall/<court>/HouseRollCall<n>.pdf`, numbered from 1
  through the two-year General Court. Its heading gives the bill, the question, the date and
  time, and the printed counts ("26 YEAS 126 NAYS 7 N/V"); each member is listed by surname
  (with an initial when two share one) after a mark: Y, N, X (not voting) or P (present).
* Senate: the public API lists the roll calls, `/api/GeneralCourts/<court>/Branches/Senate/
  RollCalls`, and gives each one's Yeas, Nays and Absent by member code. The PDF,
  `/RollCall/<court>/SenateRollCall<n>.pdf`, names the bill and the question. The bill's roll
  call page, `/Bills/<court>/<bill>/RollCall`, gives the date, the status, and the counts.

Positions say aye and nay (AGENTS.md rule 9). Times are Eastern (rule 7).
"""

from __future__ import annotations

import html
import io
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pypdf

from kestrel_ingest.congress.votes import direction, motion_kind, result
from kestrel_ingest.snapshot import CastPosition, CastSnap, VoteSnap

TZ = "America/New_York"
BASE = "https://malegislature.gov"
SOURCE = "ma-malegislature"  # ingest.raw_objects.source and the vote source_key prefix
CHAMBER_ID = {"House": "ma-lower", "Senate": "ma-upper"}


def house_pdf_url(court: int, n: int) -> str:
    return f"{BASE}/RollCall/{court}/HouseRollCall{n}.pdf"


def senate_pdf_url(court: int, n: int) -> str:
    return f"{BASE}/RollCall/{court}/SenateRollCall{n}.pdf"


def senate_list_url(court: int) -> str:
    return f"{BASE}/api/GeneralCourts/{court}/Branches/Senate/RollCalls"


def senate_detail_url(court: int, n: int) -> str:
    return f"{BASE}/api/GeneralCourts/{court}/Branches/Senate/RollCalls/{n}"


def bill_roll_calls_url(court: int, bill: str) -> str:
    return f"{BASE}/Bills/{court}/{bill}/RollCall"


LEADERSHIP_URL = f"{BASE}/Legislators/Leadership/House"


def court_number(identifier: str) -> int | None:
    """The General Court number of an Open States session identifier ('194th' -> 194)."""
    m = re.fullmatch(r"(\d+)(?:st|nd|rd|th)", identifier.strip())
    return int(m[1]) if m else None


def pdf_text(body: bytes) -> str:
    reader = pypdf.PdfReader(io.BytesIO(body))
    return "\n".join(p.extract_text(extraction_mode="layout") for p in reader.pages)


@dataclass(frozen=True)
class BillRef:
    bill_type: str  # 'H' or 'S'
    number: int

    @property
    def key(self) -> str:  # the site's bill id, 'H5700'
        return f"{self.bill_type}{self.number}"


_BILL = re.compile(r"^([HS])\.\s*(\d{1,5})\b\s*(?:,\s*(?:as\s+)?amended\b)?\s*(.*)$", re.I)


@dataclass(frozen=True)
class HouseRollCall:
    number: int
    bill: BillRef | None
    motion: str
    voted_at: datetime
    counts: dict[str, int]  # by position
    casts: tuple[tuple[str, CastPosition], ...]  # (name as printed, position)


_MARKS: dict[str, CastPosition] = {"Y": "aye", "N": "nay", "X": "not_voting", "P": "present"}
_CAST = re.compile(r"(?:^|(?<=\s))([YNXP])\s{2,}(\S.*?)(?=\s{2,}[YNXP]\s{2,}|\s*$)")
_HOUSE_NO = re.compile(r"No\.\s*(\d+)\s+(\d+)\s+YEAS\s+(\d+)\s+NAYS\s+(\d+)\s+N/V")
_WHEN = re.compile(r"(\d{2}/\d{2}/\d{4})\s+(\d{1,2}:\d{2}\s*[AP]M)")


def parse_house(body: bytes) -> HouseRollCall:
    text = pdf_text(body)
    no = _HOUSE_NO.search(text)
    when = _WHEN.search(text)
    if no is None or when is None:
        raise ValueError("not a House roll call")
    head = text[: no.start()]
    head = head.replace("MASSACHUSETTS HOUSE OF REPRESENTATIVES", " ").replace("Yea and Nay", " ")
    head = " ".join(head.replace(when[0], " ").split())
    m = _BILL.match(head)
    bill = BillRef(m[1].upper(), int(m[2])) if m else None
    motion = (m[3] if m else head).strip()
    voted_at = datetime.strptime(f"{when[1]} {when[2]}", "%m/%d/%Y %I:%M %p")
    casts: list[tuple[str, CastPosition]] = []
    for line in text[no.end() :].splitlines():
        if "=AFTER VOTE" in line or "=PRESENT" in line:
            break
        for mark, name in _CAST.findall(line):
            casts.append((name.strip(), _MARKS[mark]))
    counts = {"aye": int(no[2]), "nay": int(no[3]), "not_voting": int(no[4])}
    present = sum(1 for _, p in casts if p == "present")
    if present:
        counts["present"] = present  # printed only as marks; N/V counts the rest
        counts["not_voting"] = max(counts["not_voting"] - present, 0)
    return HouseRollCall(
        int(no[1]), bill, motion, voted_at.replace(tzinfo=ZoneInfo(TZ)), counts, tuple(casts)
    )


@dataclass(frozen=True)
class SenatePdf:
    number: int
    bill: BillRef | None
    motion: str


_SENATE_HEAD = re.compile(r"Senate\s*--\s*Roll Call\s*#\s*(\d+)")
_SENATE_BILL = re.compile(r"([HS])\.\s*(\d{1,5})\s*--\s*(.+)")


def parse_senate_pdf(body: bytes) -> SenatePdf:
    text = pdf_text(body)
    head = _SENATE_HEAD.search(text)
    if head is None:
        raise ValueError("not a Senate roll call")
    rest = text[head.end() :].split("YEAS.")[0]
    lines = [" ".join(line.split()) for line in rest.splitlines() if line.strip()]
    first = lines[0] if lines else ""
    m = _SENATE_BILL.search(first)
    if m is None:
        return SenatePdf(int(head[1]), None, first.lstrip("- ").strip())
    return SenatePdf(int(head[1]), BillRef(m[1].upper(), int(m[2])), m[3].strip())


@dataclass(frozen=True)
class SenateCasts:
    number: int
    casts: tuple[tuple[str, CastPosition], ...]  # (member code, position)


def parse_senate_detail(body: bytes) -> SenateCasts:
    doc = json.loads(body)
    casts: list[tuple[str, CastPosition]] = []
    for field, position in (("Yeas", "aye"), ("Nays", "nay"), ("Absent", "not_voting")):
        for member in doc.get(field) or []:
            casts.append((str(member["MemberCode"]), position))  # type: ignore[arg-type]
    return SenateCasts(int(doc["RollCallNumber"]), tuple(casts))


def parse_senate_list(body: bytes) -> list[int]:
    return sorted(int(r["RollCallNumber"]) for r in json.loads(body))


@dataclass(frozen=True)
class BillRollCall:
    chamber: str
    number: int
    voted_on: date
    motion: str
    status: str
    counts: dict[str, int]


_TABLE = re.compile(
    r'<caption class="sr-only">\s*(House|Senate) Roll Call #(\d+)\s*'
    r'<span class="pull-right">([^<]+)</span>(.*?)</table>',
    re.S,
)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def parse_bill_roll_calls(page: bytes) -> list[BillRollCall]:
    """The roll calls a bill's roll call page lists."""
    found = []
    for chamber, number, day, body in _TABLE.findall(page.decode("utf-8", "replace")):
        title = re.search(r'class="titleCol">(.*?)</td>', body, re.S)
        status = re.search(r'class="statusCol">(.*?)</td>', body, re.S)
        status_text = _text(status[1]) if status else ""
        nums = re.search(r"Yea - (\d+) Nay - (\d+)(?: Absent/Not Voting - (\d+))?", status_text)
        counts = {}
        if nums:
            counts = {"aye": int(nums[1]), "nay": int(nums[2]), "not_voting": int(nums[3] or 0)}
        found.append(
            BillRollCall(
                chamber,
                int(number),
                datetime.strptime(day.strip(), "%B %d, %Y").date(),
                _text(title[1]) if title else "",
                status_text.split(" Yea - ")[0].strip(),
                counts,
            )
        )
    return found


def speaker_code(page: bytes) -> str | None:
    """The member code of the Speaker on the House leadership page."""
    text = page.decode("utf-8", "replace")
    i = text.find("Speaker of the House")
    if i < 0:
        return None
    codes = re.findall(r"/Legislators/Profile/(\w+)", text[max(0, i - 2000) : i])
    return codes[-1] if codes else None


def member_code_of(url: str) -> str | None:
    m = re.search(r"malegislature\.gov/Legislators/Profile/(\w+)", url, re.I)
    return m[1].upper() if m else None


def fold(name: str) -> str:
    """A name for matching: accents dropped, lower case, spaces collapsed."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return " ".join(plain.replace("-", " ").lower().split())


def house_name(raw: str) -> tuple[str, str | None]:
    """A House roll call name as (surname, initial): 'Moran, F.' -> ('moran', 'f'),
    '--Jones--' -> ('jones', None), 'Tyler *' -> ('tyler', None)."""
    name = raw.replace("*", " ").strip(" -")
    m = re.fullmatch(r"(.+?),?\s+([A-Za-z])\.", name.strip())
    if m:
        return fold(m[1]), m[2].lower()
    return fold(name), None


SPEAKER = "Mr. Speaker"


def threshold(motion: str) -> str:
    """What the roll call needs (decision 0095). Two-thirds of those present and voting: a
    veto override (Mass. Const. pt. 2, c. 1, s. 1, art. 2), an emergency preamble (amend.
    art. 48), a state loan (amend. art. 62), and a taking of protected land (amend. art. 97);
    the Senate marks these '(2/3)'. Anything else needs a majority of those voting."""
    m = motion.lower()
    two_thirds = (
        "(2/3)",
        "objections of the governor",
        "emergency preamble",
        "state loan",
        "land taking",
    )
    if any(t in m for t in two_thirds):
        return "two_thirds_present"
    return "majority_voting"


def ma_motion_kind(motion: str) -> str:
    m = motion.lower()
    if "objections of the governor" in m:
        return "override"
    if "emergency preamble" in m:
        return "other"
    if "engross" in m or "enact" in m or "ordering to a third reading" in m:
        return "passage"
    if "decision of the chair" in m or "decis ion of the chair" in m:
        return "procedural"
    return motion_kind(motion)


def counted_result(counts: dict[str, int], need: str) -> str:
    """The outcome from the printed counts: the House PDF does not print one."""
    aye, nay = counts.get("aye", 0), counts.get("nay", 0)
    if need == "two_thirds_present":
        return "pass" if aye * 3 >= (aye + nay) * 2 and aye > 0 else "fail"
    return "pass" if aye > nay else "fail"


def status_result(status: str) -> str | None:
    s = status.lower()
    if "prevailed" in s and "not" not in s:
        return "pass"
    if "failed" in s or "rejected" in s or "did not prevail" in s:
        return "fail"
    return result(status)


def source_key(court: int, chamber: str, n: int) -> str:
    return f"{SOURCE}:{court}:{chamber}:{n}"


def house_snap(court: int, roll: HouseRollCall, person: dict[str, str | None]) -> VoteSnap:
    """A House roll call as a VoteSnap. `person` maps a printed name to a core.people id."""
    need = threshold(roll.motion)
    kind = ma_motion_kind(roll.motion)
    return VoteSnap(
        source_key=source_key(court, "House", roll.number),
        day_seq=roll.number,
        chamber_id="ma-lower",
        voted_on=roll.voted_at.date(),
        voted_at=roll.voted_at,
        motion=roll.motion[:500] or f"Roll call {roll.number}",
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, roll.motion),  # type: ignore[arg-type]
        threshold=need,  # type: ignore[arg-type]
        record_kind="roll_call",
        result=counted_result(roll.counts, need),  # type: ignore[arg-type]
        reported_counts=dict(roll.counts),
        casts=tuple(
            CastSnap(name_raw=name, position=pos, person_id=person.get(name), source_member_id=name)
            for name, pos in roll.casts
        ),
    )


def senate_snap(
    court: int,
    pdf: SenatePdf,
    casts: SenateCasts,
    listed: BillRollCall,
    names: dict[str, str],
    person: dict[str, str | None],
) -> VoteSnap:
    """A Senate roll call as a VoteSnap. `names` and `person` map a member code to a name and
    to a core.people id."""
    motion = listed.motion or pdf.motion
    kind = ma_motion_kind(motion)
    return VoteSnap(
        source_key=source_key(court, "Senate", casts.number),
        day_seq=casts.number,
        chamber_id="ma-upper",
        voted_on=listed.voted_on,
        motion=motion[:500] or f"Roll call {casts.number}",
        motion_kind=kind,  # type: ignore[arg-type]
        direction=direction(kind, motion),  # type: ignore[arg-type]
        threshold=threshold(f"{motion} {pdf.motion}"),  # type: ignore[arg-type]
        record_kind="roll_call",
        result=status_result(listed.status),  # type: ignore[arg-type]
        reported_counts=dict(listed.counts),
        casts=tuple(
            CastSnap(
                name_raw=names.get(code, code),
                position=pos,
                person_id=person.get(code),
                source_member_id=code,
            )
            for code, pos in casts.casts
        ),
    )


def eastern_now() -> datetime:
    return datetime.now(ZoneInfo(TZ))
