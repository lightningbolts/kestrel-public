"""California Secretary of State lobbying reports, from the daily CAL-ACCESS raw data zip (K-995,
decision 0885).

The zip is 1.6 GB, nearly all of it campaign finance. Only its directory and three members are read,
by byte range: the reports' cover pages, the payments to firms, and the summary lines. A member
whose size and CRC-32 did not change is taken from the raw store.

A Form 635 (an employer or coalition) or 645 (a person who spent $5,000 or more) is one
organization's quarter. It gives a row for each lobbying firm paid, and one for the
organization's own staff and other payments. The firms' own Form 625 reports the same money again,
so it gives a firm's id and the bills it lobbied for each client, and never an amount. The file's
addresses, phones and emails are never read, and an employer who is a person is not stored."""

from __future__ import annotations

import hashlib
import re
import struct
import sys
import zlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Any, NamedTuple, Protocol, cast

from kestrel_ingest.backfill.rawstore import object_key, record_raw, replace_payload
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying.orgs import normalize_org_name
from kestrel_ingest.lobbying.states.base import Fetcher, Report, Slice, SourceError, digest_of

URL = "https://campaignfinance.cdn.sos.ca.gov/dbwebexport.zip"
PAGE = (
    "https://www.sos.ca.gov/campaign-lobbying/helpful-resources/"
    "raw-data-campaign-finance-and-lobbying-activity"
)
VERSION = "ca-2"  # change when the rows built from the same members change
COVERS, PAYMENTS, SUMMARY = (
    f"CalAccess/DATA/{name}_CD.TSV" for name in ("CVR_LOBBY_DISCLOSURE", "LPAY", "SMRY")
)
MEMBERS = (COVERS, PAYMENTS, SUMMARY)
TAIL = 65_536  # the end of the zip, which holds its whole directory (15 kB)
MAX_BODY = 256 * 1024 * 1024  # an answer over this is not the range asked for
CHUNK = 1 << 18
PLAIN = 1 << 22  # bytes unpacked at once
TEXT = "LBY_ACTVTY"  # the only free text in the members read
# The widths of the two activity fields: a longer text is cut there, and so may its last number be.
COVER_TEXT, PAYMENT_TEXT = 400, 200
LINE_MAX = 1 << 16  # bytes; the longest line on 2026-12-23 had 1,052
# Reports or amounts that may be unreadable before the whole file is refused. On 2026-12-23 there
# were none in 151,089 current reports: a few are a filer's slip, and this many a changed file.
UNREAD_MAX = 25
SLACK = 500  # cents: the rounding between a report's lines and its sums
LINES = {"A": 0, "B": 1, "C": 2, "D": 3, "ABCD": 4, "AB": 4}  # a summary line's place in Cover.sums
REQUIRED = {"F635": (0, 1, 2, 3), "F645": (0, 1)}  # the lines whose sum is a report's spending


# --- the zip, by range ------------------------------------------------------------------------


class RangeClient(Protocol):
    def get(
        self, url: str, *, etag: str | None = None, headers: Mapping[str, str] | None = None,
        max_bytes: int | None = None,
    ) -> Response: ...  # fmt: skip


class Entry(NamedTuple):
    name: str
    crc: int
    packed: int
    size: int
    start: int
    end: int  # where the next member, or the directory, starts


def directory(tail: bytes) -> dict[str, Entry]:
    """The zip's entries, from the last bytes of the file."""
    at = tail.rfind(b"PK\x05\x06")
    if at < 0 or len(tail) - at < 22:
        raise SourceError("the zip's end record is missing")
    count, length, offset, comment = struct.unpack("<HLLH", tail[at + 10 : at + 22])
    if at + 22 + comment != len(tail):
        raise SourceError("the zip's end record is not at its end")
    if tail[max(at - 20, 0) : max(at - 16, 0)] == b"PK\x06\x07":  # a zip64 end record comes first
        at = tail.rfind(b"PK\x06\x06", 0, at)
        if at < 0:
            raise SourceError("the zip's 64-bit end record is missing")
        count, length, offset = struct.unpack("<QQQ", tail[at + 32 : at + 56])
    here = at - length
    if here < 0:
        raise SourceError("the zip's directory is not in the bytes read")
    found = []
    while tail[here : here + 4] == b"PK\x01\x02" and here < at:
        method, crc, packed, size, name, extra, note, start = struct.unpack(
            "<10xH4xLLLHHH8xL", tail[here : here + 46]
        )
        text = tail[here + 46 : here + 46 + name].decode("utf-8", "replace")
        found.append((start, text, method, crc, packed, size))
        here += 46 + name + extra + note
    if here != at or len(found) != count:
        raise SourceError(f"the zip's directory holds {len(found)} of {count} entries")
    found.sort()
    ends = [f[0] for f in found[1:]] + [offset]
    out = {}
    for (start, text, method, crc, packed, size), end in zip(found, ends, strict=True):
        if text in MEMBERS:
            if method != 8 or 0xFFFFFFFF in (packed, size, start):
                raise SourceError(f"{text}: not a plain deflated member")
            out[text] = Entry(text, crc, packed, size, start, end)
    if missing := [m for m in MEMBERS if m not in out]:
        raise SourceError(f"the zip has no {', '.join(missing)}")
    return out


def lines(entry: Entry, body: bytes) -> Iterator[bytes]:
    """A member's lines, unpacked a piece at a time. The size and the CRC-32 are checked after the
    last line, so a caller keeps nothing until the lines have run out."""
    if body[:4] != b"PK\x03\x04" or len(body) < 30:
        raise SourceError(f"{entry.name}: the bytes are not a zip member")
    name, extra = struct.unpack("<HH", body[26:30])
    first = 30 + name + extra
    if body[30 : 30 + name].decode("utf-8", "replace") != entry.name:
        raise SourceError(f"{entry.name}: the bytes are another member's")
    packed = memoryview(body)[first : first + entry.packed]
    if len(packed) != entry.packed:
        raise SourceError(f"{entry.name}: {len(packed)} of {entry.packed} bytes")
    unzip = zlib.decompressobj(-15)
    crc = size = 0
    rest = b""
    try:
        for at in range(0, len(packed), CHUNK):
            left: bytes | memoryview = packed[at : at + CHUNK]
            more = True
            while more:
                plain = unzip.decompress(left, PLAIN)
                left = unzip.unconsumed_tail
                more = bool(left) or len(plain) == PLAIN  # a full piece may have a next one
                crc, size = zlib.crc32(plain, crc), size + len(plain)
                whole = (rest + plain).split(b"\n")
                rest = whole.pop()
                if max(map(len, whole), default=0) > LINE_MAX or len(rest) > LINE_MAX:
                    raise SourceError(f"{entry.name}: a line is over {LINE_MAX} bytes")
                for line in whole:
                    yield line[:-1] if line[-1:] == b"\r" else line
    except zlib.error as err:
        raise SourceError(f"{entry.name}: {err}") from err
    if rest:
        yield rest.removesuffix(b"\r")
    if not unzip.eof or size != entry.size or crc != entry.crc:
        raise SourceError(f"{entry.name}: the unpacked bytes fail their checksum")


WHOLE, MENDED, BROKEN = range(3)  # how a row was read
_FORM = re.compile(r"F\d{3}")


def table(
    entry: Entry, body: bytes, columns: tuple[str, ...], forms: tuple[str, ...]
) -> Iterator[tuple[int, list[str]]]:
    """The named columns of each row of these forms, and how the row was read.

    Every column is found by its name in the header. A tab typed inside the one free text gives a
    row too many cells: the columns before the text are then counted from the left and those after
    it from the right (MENDED; the caller checks what it can). Any other row of the wrong length is
    BROKEN, and its cells are only a guess. The forms are looked for in the whole line first,
    because most rows need not be split."""
    rows = lines(entry, body)
    header = next(rows, b"").decode("utf-8", "replace").split("\t")
    if gone := [c for c in columns if c not in header]:
        raise SourceError(f"{entry.name}: no column {', '.join(gone)}")
    at = [header.index(c) for c in columns]
    form = header.index("FORM_TYPE")
    text = header.index(TEXT) if TEXT in header else None
    only = re.compile("|".join(forms).encode())
    for raw in rows:
        if not only.search(raw):
            continue
        cells = raw.decode("utf-8", "replace").split("\t")
        more, how = len(cells) - len(header), WHOLE
        if more > 0 and text is not None:
            how = MENDED
            cells[text : text + more + 1] = [" ".join(cells[text : text + more + 1])]
        elif more:
            how = BROKEN
            cells += [""] * -more
        if how != WHOLE and not _FORM.match(cells[form]):
            how = BROKEN
        if how == BROKEN or cells[form] in forms:
            yield how, [cells[i] for i in at]


# --- names, dates and amounts -----------------------------------------------------------------

_LAST = re.compile(r"^(.+?)\s*[;,]\s*((?:[\w&]+\s+){1,3}of(?:\s+the)?|the)$", re.I)


_CONTACT = re.compile(r"\S+@\S+\.\w+|\(?\b\d{3}\)?[ .-]{1,2}\d{3}[ .-]\d{4}\b")


def tidy(value: str) -> str:
    return " ".join(value.replace("\0", " ").split())


def activity(value: str, width: int) -> str:
    """A text without the few phones and emails written in one, and with an ellipsis where the
    field's width cut it."""
    cut = len(value) >= width and not value[-1].isspace()
    return tidy(_CONTACT.sub("[contact]", value)) + ("…" if cut else "")


def name_of(value: str) -> str:
    """'CORONADO; CITY OF' is 'CITY OF CORONADO': the file writes some names by their last word."""
    text = tidy(value)
    m = _LAST.match(text)
    return f"{m[2]} {m[1]}" if m else text


def cents(value: str) -> int | None:
    """An amount in cents, which takes a third of a Decimal's memory: a run holds a million of
    them. None when the cell is empty or is not a plain number: never 0, which is an amount."""
    try:
        out = Decimal(value.strip())
    except InvalidOperation:
        return None
    return int((out * 100).to_integral_value()) if out.is_finite() else None


def dollars(amount: int) -> Decimal:
    return Decimal(amount).scaleb(-2)


def day(value: str) -> date | None:
    try:
        return datetime.strptime(value.split(" ", 1)[0], "%m/%d/%Y").date()
    except ValueError:
        return None


Quarter = tuple[int, int]


def quarter_of(when: date) -> Quarter:
    return when.year, (when.month + 2) // 3


def bounds(quarter: Quarter) -> tuple[date, date]:
    year, q = quarter
    after = date(year + q // 4, q * 3 % 12 + 1, 1)
    return date(year, q * 3 - 2, 1), date.fromordinal(after.toordinal() - 1)


def quarter(start: date | None, end: date | None, filed: date | None) -> Quarter | None:
    """The quarter a report covers. In about 1 of 175 the two dates are not of one quarter ('6/1'
    for '7/1', the year 2106). Then it is the one that ended just before the report was filed, when
    a date names it, else a start date on a quarter's first day, else an end date already past."""
    named = [quarter_of(d) for d in (start, end) if d]
    if not named or len(named) == 2 and named[0] == named[1]:
        return named[0] if named else None
    if filed is None:
        return None
    this = quarter_of(filed)
    before = (this[0] - 1, 4) if this[1] == 1 else (this[0], this[1] - 1)
    for want in (before, this):
        if want in named:
            return want
    if start and start <= filed and start == bounds(quarter_of(start))[0]:
        return quarter_of(start)
    return quarter_of(end) if end and end <= filed else None


# --- bills ------------------------------------------------------------------------------------

_WORDS = {"assembly bill": "AB", "senate bill": "SB"}
_BILL = re.compile(
    r"(?<![\w.])(ACA|SCA|ACR|SCR|AJR|SJR|SR|HR|H\.R\.|[AS]\.?B\.?|assembly\s+bill|senate\s+bill)"
    r"(?:['’]?s)?"
    r"(?:\s?-?x\s?-?(\d)(?=[\s\-#]))?[\s\-#:.]*(?:nos?\.\s*)?0*(\d{1,4})(?![\w])",
    re.I,
)
# Another number of the same type: '84, 515' and '253 and 261'.
_NEXT = re.compile(r"\s*(?:,|&|/|\band\b|,\s*(?:and|&))\s*#?\s*0*(\d{1,4})(?![\w%])", re.I)
_JOINED = re.compile(r"\s*(?:,|&|/|,?\s*\band\b)\s*", re.I)
_PAIRED = re.compile(r"\s*(?:&|/|\band\b)\s*", re.I)
_LISTED = re.compile(r"\s*(?:[,;&/.():\]]|--|and\b|$|[AS][A-Z]{1,2}s?\b)", re.I)
# A law of an earlier session: 'SB 54 implementation', 'SB 253 (Wiener, 2023)', 'Chapter 5'.
_LAW_AFTER = re.compile(
    r"[\s\-:(]*(?:implement|regulation|rulemaking|guidelines|chapter|ch\.)", re.I
)
_LAW_BEFORE = re.compile(
    r"(?:implement\w*|regulations?|rulemaking|pursuant\s+to|enacted\s+by|under)"
    r"\s+(?:(?:of|for|on|re|regarding|the)[\s:]+)*$",
    re.I,
)
_YEAR_AFTER = re.compile(
    r"\s*(?:\([^)]{0,40}?|of\s+|,?\s*stat\w*\.?\s+(?:of\s+)?)\b((?:19|20)\d\d)\b", re.I
)


def session_of(year: int) -> str:
    """The two-year session's identifier in core.sessions: 2026 is in '20252026'."""
    first = year - (year + 1) % 2
    return f"{first}{first + 1}"


def bills(text: str, year: int) -> tuple[list[tuple[str, str, int]], int]:
    """The bills a text surely names, as (session, type, number), and how many it may name.

    Left out and counted: a law an agency is carrying out and a bill of another session's year (its
    number is another bill's today), 'HR 1' (as often the federal bill) and 'SR 37' (a state route),
    a listed number that reads as a year, and the last number of a text cut at the field's width."""
    session = session_of(year)
    found: dict[tuple[str, str, int], None] = {}
    unsure = 0

    def of_now(at: int) -> bool:
        if _LAW_AFTER.match(text, at):
            return False
        stated = _YEAR_AFTER.match(text, at)
        return stated is None or session_of(int(stated[1])) == session

    # Each bill or list in turn: its place in the text, the bills, and whether it names old laws.
    named: list[tuple[int, int, list[tuple[str, str, int]], bool]] = []
    for m in _BILL.finditer(text):
        words = " ".join(m[1].lower().split())
        kind = _WORDS.get(words) or words.replace(".", "").upper()
        special = m[2]
        where = f"{session} Special Session {special}" if special else session
        kind += f"X{special}" if special else ""
        at = m.end()
        group = [(int(m[3]), at)]
        while more := _NEXT.match(text, at):
            number, after = int(more[1]), more.end()
            if not _LISTED.match(text, after):
                break
            if abs(number - year) <= 10:
                unsure += 1
            else:
                group.append((number, after))
            at = after
        between = text[named[-1][1] : m.start()] if named else "-"
        # An unsure type says nothing of the bills beside it: 'HR 1, AB 123' names AB 123.
        old = bool(_LAW_BEFORE.search(text, max(0, m.start() - 40), m.start()))
        # Two laws: 'implementation of SB 253, SB 261' and 'AB 793 and SB 54 implementation'.
        old = old or bool(named and named[-1][3] and _JOINED.fullmatch(between))
        if not of_now(at):
            old = True
            if named and _PAIRED.fullmatch(between) and not named[-1][3]:
                named[-1] = (*named[-1][:3], True)
        sure = []
        for number, stop in group:
            if number == 0 or text[stop : stop + 1] == "…" or not of_now(stop):
                unsure += 1
            else:
                sure.append((where, kind, number))
        if kind in ("HR", "SR"):
            unsure += len(sure)
            sure = []
        named.append((m.start(), at, sure, old))
    for _, _, sure, old in named:
        if old:
            unsure += len(sure)
        else:
            found.update(dict.fromkeys(sure))
    return list(found), unsure


# --- the reports ------------------------------------------------------------------------------


class Text(NamedTuple):
    """One activity text that names a bill, as written, and those bills. Any other text is dropped
    as soon as it is read: the years loaded hold 300,000 of them."""

    written: str
    bills: tuple[tuple[str, str, int], ...]


class Paid(NamedTuple):
    """One line of payments: to a firm (Form 635), or from a client (Form 625)."""

    first: str  # an individual's first name, or a contact's at the firm
    last: str
    cents: int | None  # None: not stated, or not readable
    text: Text | None

    @property
    def name(self) -> str:
        return f"{self.first} {self.last}" if _is_person(self.last, self.first) else self.last


@dataclass(slots=True)
class Cover:
    """The newest amendment of one report."""

    filing: int
    form: str
    filer: str
    name: str
    quarter: Quarter
    filed: date
    text: Text | None
    paid: list[Paid] = field(default_factory=list)
    # By LINES, in cents. None: the line is absent, or cannot be read. A stated zero is 0.
    sums: list[int | None] = field(default_factory=lambda: [None] * 5)
    lines_read: int = 0  # a bit for each line of LINES that the summary has

    @property
    def any_money(self) -> bool:
        return any(self.sums) or any(p.cents for p in self.paid)


def text_of(value: str, width: int, year: int, counts: Counter[str]) -> Text | None:
    written = activity(value, width)
    found, unsure = bills(written, year)
    counts["bills_unsure"] += unsure
    return Text(written, tuple(found)) if found else None


_COVER_COLUMNS = (
    "FILING_ID", "AMEND_ID", "FORM_TYPE", "FILER_ID", "FILER_NAML", "FILER_NAMF", "RPT_DATE",
    "FROM_DATE", "THRU_DATE", "LBY_ACTVTY",
)  # fmt: skip
_PAY_COLUMNS = (
    "FILING_ID", "AMEND_ID", "FORM_TYPE", "EMPLR_NAML", "EMPLR_NAMF", "LBY_ACTVTY", "PER_TOTAL",
    "FEES_AMT", "REIMB_AMT", "ADVAN_AMT",
)  # fmt: skip
_SUM_COLUMNS = ("FILING_ID", "AMEND_ID", "LINE_ITEM", "FORM_TYPE", "AMOUNT_A")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}$")  # what a filer's page address allows


def _is_person(last: str, first: str) -> bool:
    """A first name beside a short last name. Beside a longer one it is a contact's."""
    return bool(first) and len(last.split()) < 3


Place = tuple[str, Quarter]  # an organization's (or a firm's) quarter


@dataclass
class Unread:
    """What the file holds but could not be read with certainty. The stored rows of these reports
    stay as they are."""

    # A spending report's id, and its organization and quarter when an earlier amendment says them.
    reports: dict[int, Place | None] = field(default_factory=dict)
    firm_reports: set[int] = field(default_factory=set)  # their older amendment stands: no money
    lines: int = 0  # lines that do not even say whose they are

    @property
    def unplaced(self) -> bool:
        return self.lines > 0 or None in self.reports.values()


def read_covers(
    rows: Iterable[tuple[int, list[str]]], floor: int, today: date, counts: Counter[str],
    unread: Unread,
) -> dict[int, tuple[int, Cover]]:  # fmt: skip
    """Report id to its newest amendment. An amendment replaces the whole report (the Secretary of
    State's FAQ, question 6), so also when it moves the report to another quarter. The newest is
    found before it is judged: when it cannot be read, an older one never lends it its money."""
    newest: dict[int, tuple[int, Cover | None]] = {}
    for how, cells in rows:
        filing, amend, form, filer, last, first, filed_on, start, end, text = cells
        if not (filing.isdecimal() and amend.isdecimal()):
            unread.lines += 1
            continue
        report, number = int(filing), int(amend)
        older = newest.get(report)
        superseded = older is not None and older[0] > number
        if superseded and unread.reports.get(report, ()) is not None:
            continue
        filed = day(filed_on)
        q = quarter(day(start), day(end), filed)
        if superseded:  # by one that cannot be read, and this one says whose it is
            if q is not None and how == WHOLE:
                unread.reports[report] = (filer, q)
            continue
        if how == BROKEN or how == MENDED and None in (filed, day(start), day(end)):
            if form == "F625":
                unread.firm_reports.add(report)
                continue
            before = older[1] if older else None
            unread.reports[report] = (before.filer, before.quarter) if before else None
            newest[report] = (number, None)
            continue
        counts["rows_mended"] += how == MENDED
        unread.reports.pop(report, None)  # this newer amendment can be read
        unread.firm_reports.discard(report)
        if q is None or q > quarter_of(today) or filed is None:
            # One filed before the years loaded was never going to be loaded.
            counts["reports_undated"] += bool(filed and filed.year >= floor)
            q = None
        elif q == quarter_of(today):
            # Filed early, as by an organization that stops lobbying. It waits for its quarter to
            # end: a handful of rows would set a quarter begun against a whole one the year before.
            counts["reports_early"] += 1
            q = None
        if q is None or filed is None or q[0] < floor:
            if number or older:  # it replaces what the report said before
                newest[report] = (number, None)
            continue
        newest[report] = (number, None)
        if form != "F625" and _is_person(tidy(last), tidy(first)):
            counts["reports_by_people"] += 1  # a private person's own lobbying is not stored
            continue
        name = name_of(f"{first} {last}" if form == "F625" else last)
        if not name or not _ID.match(filer):
            counts["reports_unnamed"] += 1
            continue
        said = text_of(text, COVER_TEXT, q[0], counts)
        newest[report] = (
            number, Cover(report, form, sys.intern(filer), sys.intern(name), q, filed, said),
        )  # fmt: skip
    return {f: (n, cover) for f, (n, cover) in newest.items() if cover is not None}


def names_of(covers: Iterable[Cover]) -> dict[str, str]:
    """One name per filer id: its newest report's, in that name's most common spelling, so that a
    change of capitals alone does not rewrite the filer's rows."""
    spelled: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    newest: dict[str, tuple[Quarter, date, int, str]] = {}
    for c in covers:
        norm = normalize_org_name(c.name)
        spelled[c.filer][norm][c.name] += 1
        newest[c.filer] = max(newest.get(c.filer, ((0, 0), date.min, 0, "")),
                              (c.quarter, c.filed, c.filing, norm))  # fmt: skip
    return {
        filer: min(spelled[filer][last[3]].items(), key=lambda i: (-i[1], i[0]))[0]
        for filer, last in newest.items()
    }


def _match_key(name: str) -> str:
    return " ".join(sorted(normalize_org_name(name).split()))


def one_each(covers: Iterable[Cover], counts: Counter[str]) -> dict[tuple[str, Quarter], Cover]:
    """One report per filer and quarter. Some filed twice instead of amending: the newest with any
    amount stands, else the newest."""
    out: dict[tuple[str, Quarter], Cover] = {}
    for c in sorted(covers, key=lambda c: (c.any_money, c.filed, c.filing)):
        counts["reports_filed_twice"] += (c.filer, c.quarter) in out
        out[c.filer, c.quarter] = c
    return out


def shares(
    cover: Cover, told: list[int | None], counts: Counter[str]
) -> tuple[int | None, int | None, list[int | None]]:
    """What a report says was paid to its own lobbyists, for everything else, and to each firm, in
    cents. None is an amount not known. `told` is what each firm's own report says this
    organization paid it, None when it does not say.

    The form's lines are A (own lobbyists), B (firms), C (activity expenses) and D (other
    payments). The stated grand total is not used: 1 report in 80 leaves it 0 over lines that are
    not.

    - B is absent: the firms' amounts stand as listed.
    - B is not the listed sum: B stands. Most often one firm is listed again for each earlier
      quarter, and gets B. With several firms no share is known, so they get none and B is in the
      organization's own row.
    - B is stated as 0 over firms listed as paid (686 reports): the firm's own report decides. Of
      the 571 lines it speaks to it gives the same amount on 347, which stand. On 87 it says 0 too,
      so nothing was paid. Another amount, or a silent firm, leaves the amount not known."""
    own, to_firms, activity, other, _ = cover.sums
    if cover.form == "F645":  # its two lines, A and B, are both other payments
        if own is None or to_firms is None:
            return None, None, []
        return 0, own + to_firms, []
    listed = [p.cents for p in cover.paid]
    if own is None and to_firms is None and activity is None and other is None:
        return None, None, [None] * len(listed)
    total = sum(c or 0 for c in listed)
    if to_firms == 0 and total:
        counts["reports_firms_zero"] += 1
        # In 67 of them the same money is on line A, C or D as well. It is counted once, as the
        # firm's.
        if total == own:
            return 0, _plus(activity, other), listed
        if total == activity:
            return own, _plus(0, other), listed
        if total == other:
            return own, _plus(activity, 0), listed
        amounts = [
            c if not c or t is not None and abs(c - t) <= SLACK else 0 if t == 0 else None
            for c, t in zip(listed, told, strict=True)
        ]
        counts["firms_unconfirmed"] += sum(1 for c, a in zip(listed, amounts, strict=True)
                                           if c and a is None)  # fmt: skip
        return own, _plus(activity, other), amounts
    rest = _plus(activity, other)
    if to_firms is None:
        return own, rest, listed
    if abs(total - to_firms) <= SLACK:
        return own, rest, [c or 0 for c in listed]  # an empty amount adds nothing to the sum
    if len({_match_key(p.last) for p in cover.paid}) == 1:
        return own, rest, [to_firms, *[0] * (len(listed) - 1)]
    return own, _plus(rest, to_firms), [None] * len(listed)


def _plus(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else a + b


Worked = dict[tuple[Quarter, str, str], list[Text]]  # by quarter, firm and client name
Told = dict[tuple[Quarter, str, str], int]


def _prefix(filer: str, q: Quarter) -> str:
    return f"ca:{q[0]}q{q[1]}:{filer}"


class Filings:
    """The reports of every year loaded, from which one year's rows are built at a time."""

    def __init__(
        self, covers: Iterable[Cover], raw_id: int, counts: Counter[str], unread: Unread
    ) -> None:
        by_form: dict[bool, list[Cover]] = {True: [], False: []}
        for c in covers:
            by_form[c.form == "F625"].append(c)
        self.raw_id, self.counts, self.unread = raw_id, counts, unread
        self.firm_names, self.client_names = names_of(by_form[True]), names_of(by_form[False])
        # A firm's name, as any of its reports writes it, to its id. Two firms of one name: neither.
        ids: dict[str, set[str]] = defaultdict(set)
        for filer, name in {(c.filer, c.name) for c in by_form[True]}:
            ids[_match_key(name)].add(filer)
        self.firm_ids = {name: min(found) for name, found in ids.items() if len(found) == 1}
        self.firms = one_each(by_form[True], counts)
        self.spenders = one_each(by_form[False], counts)
        for place in unread.reports.values():
            if place:  # its stored rows stay, so no other report may write there
                self.spenders.pop(place, None)

    def kept(self, year: int, reports: list[Report]) -> Callable[[str], bool] | None:
        """Which stored rows of the year stay although the file no longer gives them: those of a
        report that cannot be read. When it is not known whose report that is, it may be that of any
        organization with no report left in a quarter."""
        held = {_prefix(*p) for p in self.unread.reports.values() if p and p[1][0] == year}
        if not held and not self.unread.unplaced:
            return None
        there = {r.source_key.rpartition(":")[0] for r in reports}

        def keep(key: str) -> bool:
            prefix = key.rpartition(":")[0]
            return prefix in held or self.unread.unplaced and prefix not in there

        return keep

    def year(self, year: int) -> list[Report]:
        """One year's rows. Its reports are let go, so memory falls as the years are written."""
        # What each firm says it lobbied for each client.
        worked: Worked = defaultdict(list)
        told: Told = {}  # and what it says that client paid it
        for (filer, q), c in self.firms.items():
            if q[0] == year:
                for line in c.paid:
                    key = q, filer, _match_key(line.name)
                    if line.text:
                        worked[key].append(line.text)
                    if line.cents is not None:
                        told[key] = told.get(key, 0) + line.cents
        out: list[Report] = []
        for (filer, q), c in sorted((k, c) for k, c in self.spenders.items() if k[1][0] == year):
            out += self._rows(filer, q, c, worked, told)
        for held in (self.firms, self.spenders):
            for k in [k for k in held if k[1][0] == year]:
                del held[k]
        return out

    def _firm(self, line: Paid) -> str | None:
        """The id of the firm a line names. An individual's firm is named by both names, another's
        by the last alone, beside its contact's first name."""
        both = self.firm_ids.get(_match_key(f"{line.first} {line.last}"))
        return both or self.firm_ids.get(_match_key(line.last))

    def _rows(self, filer: str, q: Quarter, c: Cover, worked: Worked, told: Told) -> list[Report]:
        """One organization's quarter."""
        counts = self.counts
        start, end = bounds(q)
        client = self.client_names[filer]
        aliases = sorted({_match_key(c.name), _match_key(client)})
        firms = [self._firm(line) for line in c.paid]
        said = [
            next((told[q, f, a] for a in aliases if (q, f, a) in told), None) if f else None
            for f in firms
        ]
        own, rest, amounts = shares(c, said, counts)
        whole = (own or 0) + (rest or 0) + sum(a or 0 for a in amounts)
        counts["reports_total_differs"] += abs(whole - (c.sums[4] or 0)) > SLACK

        def row(key: str, filer_id: str, name: str) -> Report:
            return Report(
                f"{_prefix(filer, q)}:{key}", filer_id, name, client, start, end, PAGE,
                client_state_id=filer, raw_id=self.raw_id,
            )  # fmt: skip

        paid: dict[str, Report] = {}
        cents_of: dict[str, int | None] = {}
        for line, firm, amount in zip(c.paid, firms, amounts, strict=True):
            norm = _match_key(line.name)
            if not norm:
                counts["firms_unnamed"] += 1
                rest = _plus(rest, amount)
                continue
            counts["firms_matched" if firm else "firms_unmatched"] += 1
            # A firm whose name matches no report keeps an id made from that name.
            key = firm or f"n-{hashlib.sha256(norm.encode()).hexdigest()[:12]}"
            if key not in paid:
                paid[key] = row(key, key, self.firm_names[firm] if firm else line.name)
                for alias in aliases:
                    for text in worked.get((q, key, alias), ()):
                        _name(paid[key], text)
            cents_of[key] = _plus(cents_of.get(key, 0), amount)
        for key, amount in cents_of.items():
            paid[key].compensation = None if amount is None else dollars(amount)
        out = list(paid.values())
        # What the organization's own text names and no firm's row does. The text is kept as
        # written beside the bills only it names.
        carried = {(p["session"], p["type"], p["number"]) for r in out for p in r.positions}
        left = Text(c.text.written, tuple(b for b in c.text.bills if b not in carried)) \
            if c.text else None  # fmt: skip
        left = left if left and left.bills else None
        # The organization's own row, unless it has no money of its own and one firm did the work.
        if own != 0 or rest != 0 or len(paid) != 1 and (left or not paid):
            mine = row("own", filer, client)
            mine.compensation = None if own is None else dollars(own)
            mine.expenses = None if rest is None else dollars(rest)
            out.append(mine)
            _name(mine, left)
        elif len(paid) == 1:
            _name(out[0], left)
        return out


def _name(report: Report, said: Text | None) -> None:
    if said is None:
        return
    report.bills.add(said.written)
    have = {(p["session"], p["type"], p["number"]) for p in report.positions}
    report.positions += [
        {"session": s, "type": t, "number": n} for s, t, n in said.bills if (s, t, n) not in have
    ]


def _changed(last_modified: str | None) -> date | None:
    try:
        return parsedate_to_datetime(last_modified).date() if last_modified else None
    except ValueError:
        return None


# --- the state --------------------------------------------------------------------------------


@dataclass
class California:
    abbr: str = "ca"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:ca/government"
    source: str = "ca-sos-lobby"
    today: date = date.max
    # One run's reading of the file, shared by its slices: they are all in the same members.
    failed: str | None = None
    etag: str | None = None  # of the directory read, or that the server says is unchanged
    changed: date = date.min  # the day the file last changed
    entries: dict[str, Entry] | None = None
    kept: dict[str, Any] = field(default_factory=dict)
    filings: Filings | None = None

    def filing(self, source_key: str) -> str:
        """One organization's quarter: the firm, or its own row, is left out of the key."""
        return source_key.rpartition(":")[0]

    def slices(self, floor: int, today: date) -> list[str]:
        self.today = today
        self.failed = self.etag = self.entries = self.filings = None
        self.kept = {}
        return [str(y) for y in range(floor, today.year + 1)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        if self.failed:
            raise SourceError(f"not read: {self.failed}")
        # A year is skipped only on what the same code made of the same years, in the same quarter
        # (a report waits for its quarter to end). The members it was made from can be read again
        # from the raw store in any case.
        same = last.get("digest") and last.get("read_as") == self._read_as(floor)
        known: dict[str, Any] = last if same else {}
        try:
            return self._read(slice_id, floor, fetch, known, last.get("members", {}))
        except Exception as err:
            self.failed = str(err) or type(err).__name__
            raise

    def _read_as(self, floor: int) -> list[Any]:
        return [VERSION, floor, *quarter_of(self.today)]

    def _read(
        self, slice_id: str, floor: int, fetch: Fetcher, known: dict[str, Any],
        before: Mapping[str, Any],
    ) -> Slice | None:  # fmt: skip
        etag = known.get("etag")
        if self.etag is None or self.entries is None and self.etag != etag:
            if not self._open(fetch, etag):
                if known.get("changed"):
                    fetch.run.counts["file_changed_on"] = known["changed"]
                fetch.unchanged = True
                return None
        elif self.entries is None:
            fetch.unchanged = True  # the server said so for an earlier year
            return None
        assert self.entries is not None and self.etag is not None
        marks = {e.name: [e.crc, e.packed] for e in self.entries.values()}
        state = {
            "etag": self.etag, "read_as": self._read_as(floor), "members": self.kept,
            "changed": int(f"{self.changed:%Y%m%d}"),
        }  # fmt: skip
        if (
            known
            and self.filings is None
            and all(before.get(m, [])[:2] == marks[m] for m in MEMBERS)
        ):
            return Slice(known["digest"], {**state, "members": before}, list)
        if self.filings is None:
            self.filings = self._load(floor, fetch, before)
            state["members"] = self.kept
        reports = self.filings.year(int(slice_id))
        fetch.run.counts.update(self.filings.counts)
        self.filings.counts.clear()
        keep = self.filings.kept(int(slice_id), reports)
        unread = self.filings.unread
        # With whose each unread report is, or None: that decides which stored rows `keep` holds.
        digest = digest_of(
            VERSION, *(r.row(self.abbr)["hash"] for r in reports),
            *([repr((sorted(unread.reports.items()), unread.lines))] if keep else []),
        )  # fmt: skip
        return Slice(digest, state, lambda: reports, keep)

    def _get(self, fetch: Fetcher, name: str, span: str, **how: Any) -> tuple[Response, int]:
        """One range, stored raw before anything reads it (rule 3)."""
        client = cast(RangeClient, fetch.client)
        headers = {"Range": f"bytes={span}", "Accept-Encoding": "identity", **how.pop("also", {})}
        resp = client.get(URL, headers=headers, max_bytes=MAX_BODY, **how)
        fetch.run.counts["requests"] += 1
        if resp.status == 304:
            return resp, 0
        raw = record_raw(
            fetch.conn, fetch.store, fetch.run.id, self.source, f"{URL}#{name}", resp.body,
            resp.status, resp.media_type,
        )  # fmt: skip
        fetch.conn.commit()
        fetch.run.counts["bytes"] += len(resp.body)
        if resp.status == 412:
            raise SourceError(f"{name}: the file changed while it was being read")
        if resp.status != 206:
            raise SourceError(f"{name}: HTTP {resp.status} for a byte range")
        return resp, raw.id

    def _open(self, fetch: Fetcher, etag: str | None) -> bool:
        """Read the directory. False when the file is the one `etag` names."""
        resp, _ = self._get(fetch, "directory", f"-{TAIL}", etag=etag)
        self.etag = etag if resp.status == 304 else resp.etag
        if resp.status == 304:
            return False
        self.changed = _changed(resp.last_modified) or self.today
        fetch.run.counts["file_changed_on"] = int(f"{self.changed:%Y%m%d}")
        if not self.etag:
            raise SourceError("the file has no ETag, so its ranges cannot be tied together")
        self.entries = directory(resp.body)
        return True

    def _member(self, entry: Entry, fetch: Fetcher, before: Mapping[str, Any]) -> bytes:
        old = before.get(entry.name)
        if old and old[:2] == [entry.crc, entry.packed]:
            key = object_key(old[3])
            stored = fetch.store.get(key) if fetch.store.exists(key) else None
            if stored is not None and hashlib.sha256(stored).hexdigest() == old[3]:
                self.kept[entry.name] = old
                fetch.run.counts["members_unchanged"] += 1
                return stored
            fetch.run.counts["members_damaged"] += stored is not None
            del stored
        resp, raw_id = self._get(
            fetch, entry.name, f"{entry.start}-{entry.end - 1}", also={"If-Match": self.etag}
        )
        if resp.etag != self.etag or len(resp.body) != entry.end - entry.start:
            raise SourceError(f"{entry.name}: {len(resp.body)} bytes, not the range asked for")
        digest = hashlib.sha256(resp.body).hexdigest()
        if old and old[3] == digest:  # a put leaves an object that is there, so also a damaged one
            replace_payload(fetch.store, resp.body)
        self.kept[entry.name] = [entry.crc, entry.packed, raw_id, digest]
        return resp.body

    def _load(self, floor: int, fetch: Fetcher, before: Mapping[str, Any]) -> Filings:
        """Read the three members one after the other, holding one packed member at a time."""
        assert self.entries is not None
        counts: Counter[str] = Counter()

        unread = Unread()

        def rows(
            name: str, columns: tuple[str, ...], *forms: str
        ) -> Iterator[tuple[int, list[str]]]:
            entry = self.entries[name]  # type: ignore[index]
            return table(entry, self._member(entry, fetch, before), columns, forms)

        newest = read_covers(
            rows(COVERS, _COVER_COLUMNS, "F625", "F635", "F645"), floor, self.today, counts, unread
        )

        def current(how: int, filing: str, amend: str) -> Cover | None:
            """The report a line belongs to, when it is one of the reports loaded."""
            if not (filing.isdecimal() and amend.isdecimal()):
                unread.lines += 1
                return None
            held = newest.get(int(filing))
            return held[1] if held and held[0] == int(amend) else None

        for how, cells in rows(PAYMENTS, _PAY_COLUMNS, "F625P2", "F635P3B"):
            filing, amend, form, last, first, work, total, *parts = cells
            cover = current(how, filing, amend)
            if cover is None or how != BROKEN and form[:4] != cover.form:
                continue
            amount = cents(total)
            # The line's own parts prove that a mended row's cells are the right ones.
            if how == BROKEN or how == MENDED and sum(cents(p) or 0 for p in parts) != amount:
                if cover.form == "F625":
                    counts["firm_lines_unread"] += 1
                else:  # it cannot be said what this organization paid
                    unread.reports[cover.filing] = (cover.filer, cover.quarter)
                    del newest[cover.filing]
                continue
            counts["rows_mended"] += how == MENDED
            counts["amounts_unread"] += amount is None and bool(total.strip())
            said = (
                text_of(work, PAYMENT_TEXT, cover.quarter[0], counts) if form == "F625P2" else None
            )
            name, contact = sys.intern(name_of(last)), sys.intern(tidy(first))
            cover.paid.append(Paid(contact, name, amount, said))
        for how, (filing, amend, line, form, stated) in rows(SUMMARY, _SUM_COLUMNS, "F635", "F645"):
            cover = current(how, filing, amend)
            if cover is None or how != WHOLE or form != cover.form or line not in LINES:
                counts["sums_unread"] += cover is not None and how != WHOLE
                continue
            cover.sums[LINES[line]] = amount = cents(stated)
            cover.lines_read |= 1 << LINES[line]
            counts["amounts_unread"] += amount is None
        for _, cover in newest.values():
            if any(not cover.lines_read >> i & 1 for i in REQUIRED.get(cover.form, ())):
                counts["reports_no_sums"] += 1
        counts["reports_unread"] = len(unread.reports) + len(unread.firm_reports)
        counts["lines_unread"] = unread.lines
        for what in ("reports_unread", "lines_unread", "firm_lines_unread", "sums_unread",
                     "amounts_unread", "reports_no_sums"):  # fmt: skip
            if counts[what] > UNREAD_MAX:
                raise SourceError(
                    f"{what}: {counts[what]}, over {UNREAD_MAX}: the file has changed"
                )
        return Filings(
            (cover for _, cover in newest.values()), self.kept[COVERS][2], +counts, unread
        )
