"""Nebraska Clerk of the Legislature lobby reports (K-1021, decision 0889).

The lobbyist registration page links the newest reports as PDFs; a legislature's own folder holds
its last ones. Two are read for a year:

- "Quarterly reports of lobbyists and principals": under each lobbyist, one block per principal
  with a line of 22 amounts for each quarter and the block's total. A report row here is one
  lobbyist, principal and quarter. `compensation` is the pay the lobbyist received from the
  principal, and `expenses` what the lobbyist spent besides paying or repaying other lobbyists,
  which is the same money again. The principals' report states the same pay from the other side
  and is not read.
- "Statement of activity": the bills each lobbyist lobbied for each principal, with a position. It
  is for the year and gives no quarter, so it goes on the pair's first quarter.

The year and the legislature are read from each file's own heading. A past legislature's folder
holds only its second year, so no first year is there to read. A lobbyist who is a person appears
only as the report's filer; the files read hold no address, phone or email."""

from __future__ import annotations

import hashlib
import io
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pypdf

from kestrel_ingest.lobbying.states import inventory
from kestrel_ingest.lobbying.states.asking import Asking
from kestrel_ingest.lobbying.states.base import (
    Fetched,
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
    is_due,
)

HOST = "https://nebraskalegislature.gov"
CURRENT = "Current"
EXPENSES, ACTIVITY = "expense_by_lobbyist", "activity_final_by_bill"
VERSION = "ne-3"
# The column line of the expense report, on every page. "P Adm" is how some pages head "E Adm".
HEADER = (
    "Q Received Comp Reimb Tot Rec Misc L Ent E Ent O Ent T Ent Lodg Trav Office L Comp L Reimb"
    " L Gift E Gift O Gift T Gift L Adm E Adm O Adm T Adm Tot Exp"
)
AMOUNTS = 22
MATCHED = "matched pairs"  # the entry's count of pairs whose bill lines found their report
# In the entry: rows that keep their bills although the statement names none, and since when.
BILLS = "bills_missed"
COMP, L_COMP, L_REIMB, TOTAL = 0, 11, 12, 21
UNREAD_MAX = 25  # blocks or lines that may be unreadable before a file is refused
_NUMBER = re.compile(r"-?\d{1,3}(?:,\d{3})*\.\d\d")
_LINE = re.compile(r"^([1-4]) \d\d/\d\d/\d{4} (.*)$")
# The block's total. A principal may be called 'Total Wine'.
_TOTAL = re.compile(r"^Total (-?\d.*)$")
# What the report adds to a name: '(Lobbyist Exempt 01/03/2019)'. It is not part of it.
_NOTE = re.compile(r" ?\([^()]*(?:Exempt|Withdr\w*)[^()]*\d\d/\d\d/\d{4}\)")
_FURNITURE = re.compile(
    r"^(CLERK OF THE LEGISLATURE'S OFFICE|.*LEGISLATURE SESSION \w+|QUARTERLY REPORTS OF .*"
    r"|JANUARY 1ST THRU .*|\d\d/\d\d/\d{4} \d\d:\d\d [ap]m .*|\d+)$"
)
# The foot of every page: when it was printed, the office, and the page's number.
_FOOT = re.compile(r"^(\d\d/\d\d/\d{4} \d\d:\d\d [ap]m) .* (\d+)$")
# A special session's 'CA' can touch the lobbyist's name: 'S1 LB2CAMines, Mick'.
_BILL = re.compile(
    r"^(?:S(\d) )?(LB|LR) ?(\d+)(?:(CA) ?| ?(CA|C ?A|A)? )(.+) (support|oppose|neutral)$"
)
_PIECE = re.compile(r"^(S\d|(S\d )?L[BR] ?\d+C?)$")  # a bill cell that wrapped
# A special session's row printed above the rest of its bill cell: 'S1 Ferrell, Beth ... oppose',
# then 'LR10C' and 'A'.
_BARE = re.compile(r"^(S\d) (?!L[BR])(.+ (?:support|oppose|neutral))$")


def url(folder: str, name: str) -> str:
    return f"{HOST}/FloorDocs/{folder}/PDF/Lobby/{name}.pdf"


def lines(body: bytes, where: str, pages: int | None = None) -> list[str]:
    """A report's text, one line each with its spaces collapsed. A cut file or a page that is not
    a PDF is refused, and so is a whole one whose printed page numbers skip or repeat one.
    `pages` reads only the first ones."""
    if not body.startswith(b"%PDF") or b"%%EOF" not in body[-1024:]:
        raise SourceError(f"{where}: not a whole PDF")
    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        read = [
            [
                " ".join(line.split())
                for line in page.extract_text(extraction_mode="layout").split("\n")
                if line.strip()
            ]
            for page in reader.pages[:pages]
        ]
    except Exception as err:  # noqa: BLE001 - pypdf raises many kinds
        raise SourceError(f"{where}: {err}") from err
    check_pages(read, where)
    return [line for page in read for line in page]


def check_pages(read: list[list[str]], where: str) -> None:
    """Every page is there, in order, and of one printing."""
    printed = ""
    for number, page in enumerate(read, 1):
        foot = _FOOT.match(page[-1]) if page else None
        if not foot or int(foot[2]) != number or foot[1] != (printed or foot[1]):
            raise SourceError(f"{where}: page {number} is missing or of another printing")
        printed = foot[1]


@dataclass
class Block:
    """One lobbyist's lines for one principal: quarter to the amounts, summed if listed twice."""

    lobbyist: str
    principal: str
    quarters: dict[int, list[Decimal]] = field(default_factory=dict)
    bad: bool = False  # a line not read, or a total that is missing or not the lines'
    nth: int = 1  # 2 for the second lobbyist the report heads with this same name


@dataclass
class Expenses:
    year: int
    legislature: int
    blocks: list[Block]
    lines: int  # quarter lines, for the shrink check
    unread: int  # lines under no lobbyist and principal


def _headed(name: str) -> bool:
    """Whether a name is in capitals, as a lobbyist's heading is. Accented letters are left as
    registered ('SALAZAR, ANAHí')."""
    return not re.search("[a-z]", name.replace("Mc", ""))


def _amounts(words: str) -> list[Decimal] | None:
    """The 22 amounts, which the text runs together when they are wide."""
    found = _NUMBER.findall(words)
    if len(found) != AMOUNTS or _NUMBER.sub("", words).strip():
        return None
    return [Decimal(n.replace(",", "")) for n in found]


def _heading(text: list[str], where: str) -> tuple[int, int]:
    top = " ".join(text[:5])
    year = re.search(r"JANUARY 1ST THRU [A-Z]+ \d{1,2}[A-Z]{2}, (\d{4})", top)
    legislature = re.search(r"(\d+)(?:ST|ND|RD|TH) LEGISLATURE SESSION", top)
    if not year or not legislature:
        raise SourceError(f"{where}: no heading of a lobbyists' quarterly report")
    return int(year[1]), int(legislature[1])


def expenses(text: list[str], where: str) -> Expenses:
    year, legislature = _heading(text, where)
    if not any(line.replace("P Adm", "E Adm") == HEADER for line in text):
        raise SourceError(f"{where}: not the columns of a lobbyists' quarterly report")
    blocks: list[Block] = []
    lobbyist = ""
    names: list[str] = []
    block: Block | None = None
    count = unread = 0
    headed: dict[str, int] = {}  # each lobbyist is headed once, so a second time is a namesake
    for line in text:
        if line.replace("P Adm", "E Adm") == HEADER:
            continue
        if line.startswith("Q Received"):
            raise SourceError(f"{where}: the columns change inside the report")
        quarter, total = _LINE.match(line), _TOTAL.match(line)
        if not quarter and not total:
            if not _FURNITURE.match(line):
                names.append(_NOTE.sub("", line))
            continue
        if names:
            if block:  # another principal before this one's total: lines may be missing
                block.bad = True
            # A lobbyist is headed in capitals, with the first principal under it.
            if len(names) == 2 and _headed(names[0]):
                lobbyist = names[0]
                nth = headed[lobbyist.casefold()] = headed.get(lobbyist.casefold(), 0) + 1
                block = Block(lobbyist, names[1], nth=nth)
            elif len(names) == 1 and lobbyist:
                block = Block(lobbyist, names[0], nth=headed[lobbyist.casefold()])
            else:
                block, lobbyist = None, ""
            if block:
                blocks.append(block)
            names = []
        found = _amounts(quarter[2] if quarter else total[1])  # type: ignore[index]
        if block is None:
            unread += 1
        elif found is None:
            block.bad = True
        elif quarter:
            count += 1
            q = int(quarter[1])
            had = block.quarters.get(q)
            block.quarters[q] = [a + b for a, b in zip(had, found, strict=True)] if had else found
        else:
            sums = [sum(col, Decimal(0)) for col in zip(*block.quarters.values(), strict=True)]
            block.bad = block.bad or sums != found
            block = None
    bad = sum(b.bad or not b.quarters for b in blocks)
    if not blocks or bad + unread > UNREAD_MAX:
        raise SourceError(f"{where}: {len(blocks)} blocks, {bad} and {unread} lines not read")
    if block is not None or names:
        raise SourceError(f"{where}: the report ends inside a block, so it may be cut")
    return Expenses(year, legislature, blocks, count, unread)


@dataclass(frozen=True)
class Named:
    special: str  # '' or the special session's number
    bill_type: str  # 'LB', 'LR', 'LBA', 'LRCA'
    number: int
    pair: str  # the lobbyist and principal as one line, without case
    position: str


def activity(text: list[str], where: str) -> tuple[int, list[Named], int]:
    """(year, one per bill line, lines not read)."""
    top = " ".join(text[:6])
    found = re.findall(r"(?:SESSION - |THRU [A-Z]+ \d\d, )(\d{4})", top)
    if "STATEMENT OF ACTIVITY" not in top or not found:
        raise SourceError(f"{where}: no heading of a statement of activity")
    if "Bill Lobbyist Name Principal Name Position" not in text:
        raise SourceError(f"{where}: not the columns of a statement of activity")
    out: list[Named] = []
    unread = 0
    wrapped = ""
    held: tuple[str, str] | None = None  # (special session, row) waiting for its bill cell

    def take(line: str) -> None:
        nonlocal unread
        bill = _BILL.match(line)
        if not bill:
            unread += bool(re.match(r"^(S\d |L[BR])", line))
            return
        suffix = (bill[4] or bill[5] or "").replace(" ", "")
        out.append(
            Named(bill[1] or "", bill[2] + suffix, int(bill[3]), bill[6].casefold(), bill[7])
        )

    for line in _bill_lines(text):
        line = _NOTE.sub("", line)
        if _PIECE.match(line) or (wrapped and line in ("A", "CA")):
            wrapped += line if line == "A" else f" {line}"
            continue
        if held:
            take(f"{held[0]} {wrapped.strip()} {held[1]}")
            held, wrapped = None, ""
        elif wrapped:
            line, wrapped = f"{wrapped} {line}".strip(), ""
        if bare := _BARE.match(line):
            held = (bare[1], bare[2])
            continue
        take(line)
    if held:
        take(f"{held[0]} {wrapped.strip()} {held[1]}")
    if not out:
        raise SourceError(f"{where}: no bill line")
    return int(found[-1]), out, unread


def _bill_lines(text: list[str]) -> Iterator[str]:
    for line in text:
        if line.startswith("Bill Lobbyist") or re.match(r"^\d\d/\d\d/\d{4} ", line):
            continue
        yield line


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


_LEGAL = frozenset(("and", "l", "c", "llc", "llp", "inc", "pc"))


def _firm(name: str) -> str:
    """A name as its words in order, without its legal form: the report heads a firm that lobbies
    like a person ('MACDONALD, LINDSAY HARR' for the principal 'Lindsay Harr MacDonald')."""
    words = sorted(w for w in re.split(r"[^\w]+", name.casefold()) if w and w not in _LEGAL)
    return " ".join(words) or name.casefold()


def _who(block: Block) -> str:
    """The lobbyist's id, from the name: the report states nothing else about a person. Namesakes
    are kept apart by their order in it."""
    return _id(block.lobbyist) + (f"-{block.nth}" if block.nth > 1 else "")


def _pair(year: int, block: Block) -> str:
    return f"ne:{year}:{_who(block)}:{_id(block.principal)}:"


def _words(block: Block) -> str:
    """The pair as a line of the statement of activity names it."""
    return f"{block.lobbyist} {block.principal}".casefold()


def _quarter(year: int, quarter: int) -> tuple[date, date]:
    last = quarter * 3
    end = date.fromordinal(date(year + last // 12, last % 12 + 1, 1).toordinal() - 1)
    return date(year, last - 2, 1), end


def _stored(
    fetch: Fetcher, jurisdiction: str, year: int
) -> dict[str, tuple[list[dict[str, Any]], list[str]]]:
    """The year's stored rows: source key to its positions and its bills as written."""
    cur = fetch.conn.cursor()
    cur.execute(
        "select source_key, positions, bills_as_written from core.lobby_reports"
        " where jurisdiction_id = %s and filer_key is not null and removed_at is null"
        " and period_start between %s and %s",
        (jurisdiction, date(year, 1, 1), date(year, 12, 31)),
    )
    found = {
        str(key): (json.loads(said) if isinstance(said, str) else said, list(bills))
        for key, said, bills in cur.fetchall()
    }
    fetch.conn.commit()
    return found


@dataclass
class Nebraska:
    abbr: str = "ne"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:ne/government"
    source: str = "ne-clerk-lobby"
    ends_when_refused: bool = True  # see live.py
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    # One run's newest expense report and the year its first page says the folder holds.
    _current: tuple[int, Fetched, int] | None = field(default=None)
    _today: date = field(default_factory=date.today)
    _clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    _now: datetime = field(init=False)  # when the run began
    _asking: Asking = field(default_factory=Asking)

    def slices(self, floor: int, today: date) -> list[str]:
        self._today = today
        self._now = self._clock()
        return [str(y) for y in range(floor, today.year + 1)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _newest(self, fetch: Fetcher) -> tuple[Fetched, int]:
        if self._current is None or self._current[0] != fetch.run.id:
            where = url(CURRENT, EXPENSES)
            got = self._asking.get(fetch, where)
            # The first page only: an unchanged report is not parsed.
            year, _ = _heading(lines(got.body, where, pages=1), where)
            self._current = (fetch.run.id, got, year)
        return self._current[1], self._current[2]

    def _legislature(self, year: int, fetch: Fetcher) -> str | None:
        """The legislature whose second year this is, by its number in core.sessions."""
        cur = fetch.conn.cursor()
        cur.execute(
            "select identifier from core.sessions where jurisdiction_id = %s"
            " and parent_id is null and kind <> 'special'"
            " and extract(year from start_date) = %s",
            (self.jurisdiction, year - 1),
        )
        found = cur.fetchone()
        fetch.conn.commit()
        return str(found[0]) if found and str(found[0]).isdigit() else None

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        year, end = int(slice_id), self.period(slice_id)[1]
        if inventory.resting(last, end, self._today):
            fetch.run.counts["slices_resting"] += 1
            return None
        current, newest = self._newest(fetch)
        if year == newest:
            folder, got = CURRENT, current
        else:
            legislature = self._legislature(year, fetch) if year < newest else None
            if not legislature:  # a first year, or one not reported yet: nothing to ask for
                return None
            folder = legislature
            got = self._asking.get(fetch, url(folder, EXPENSES), ok=(200, 404))
            if got.status == 404:
                return self._absent(slice_id, last, fetch)
        acts = self._asking.get(fetch, url(folder, ACTIVITY), ok=(200, 404))
        listed = acts.body if acts.status == 200 else b""
        # A report can hold a quarter that has not begun, which is left out: the same bytes are
        # read again once it has.
        begun = (self._today.month + 2) // 3 if year == self._today.year else 4
        # And when bills have waited long enough to go, which the shared layer's notes do not cover.
        waiting: dict[str, str] = last.get(BILLS, {})
        due = [t for t in waiting.values() if self.allow_loss or is_due(t, self._now)]
        again = [f"bills since {max(due)}"] if due else []
        digest = digest_of(VERSION, str(begun), got.body, listed, *again)
        if same := inventory.unchanged(digest, last, end, self._today):
            if waiting:
                same.state[BILLS] = waiting
            return same
        return self._changed(slice_id, folder, digest, got, acts, last, fetch)

    def _absent(self, slice_id: str, last: dict[str, Any], fetch: Fetcher) -> Slice | None:
        """A folder without the report. A year never loaded is noted, so that a closed one is
        asked for once a quarter; a stored one is an error and keeps its rows."""
        if last.get("rows"):
            raise SourceError(f"{slice_id}: the report is gone; the stored rows stay")
        fetch.run.counts["years_without_reports"] += 1
        end = self.period(slice_id)[1]
        return Slice(digest_of(VERSION), inventory.entry({}, end, self._today), lambda: [])

    def _changed(
        self, slice_id: str, folder: str, digest: str, got: Fetched, acts: Fetched,
        last: dict[str, Any], fetch: Fetcher,
    ) -> Slice:  # fmt: skip
        before: dict[str, int] = last.get("rows", {})
        year, where = int(slice_id), url(folder, EXPENSES)
        read = expenses(lines(got.body, where), where)
        if read.year != year:
            raise SourceError(f"{where}: it reports {read.year}, not {year}")
        named: list[Named] = []
        unread = 0
        if acts.status == 200:
            listing = url(folder, ACTIVITY)
            stated, named, unread = activity(lines(acts.body, listing), listing)
            # The current folder's two files change on their own days: a new year's first
            # report stands without the old year's statement.
            if stated != year:
                if folder != CURRENT or before.get(ACTIVITY):
                    raise SourceError(f"{listing}: it lists {stated}, not {year}")
                named, unread = [], 0
            if unread > UNREAD_MAX:
                raise SourceError(f"{listing}: {unread} bill lines cannot be read")
        counted = {EXPENSES: read.lines}
        if named or before.get(ACTIVITY):
            counted[ACTIVITY] = len(named) + unread
            # Names written another way would match no report and take every bill away.
            pairs = {_words(b) for b in read.blocks}
            counted[MATCHED] = len(pairs & {line.pair for line in named})
        inventory.check_rows(slice_id, before, counted, self.allow_loss)
        bad = [b for b in read.blocks if b.bad or not b.quarters]
        fetch.run.counts["lines_unread"] += len(bad) + read.unread + unread
        # A block that cannot be read keeps all of its pair's stored rows, another block of the
        # pair or not. A line under no name, or a bill
        # line that cannot be read, does not say whose it is, so the year's stored rows stay.
        marks = {_pair(year, b) for b in bad}
        if before and (read.unread or unread):
            raise SourceError(f"{slice_id}: lines that cannot be read; the stored rows stay")
        state = inventory.entry(counted, self.period(slice_id)[1], self._today)
        waiting: dict[str, str] = last.get(BILLS, {})

        def build() -> list[Report]:
            stored = _stored(fetch, self.jurisdiction, year)
            out = self._build(read, named, marks, where, got.raw_id, fetch)
            # A row that is gone waits in the shared layer (decision 0908). One that stays while its
            # pair's bills are all gone from the statement keeps them here for as long.
            kept: dict[str, str] = {}
            for k, rep in out.items():
                if rep.positions or k not in stored or not stored[k][0]:
                    continue
                first = waiting.get(k)
                if self.allow_loss or first and is_due(first, self._now):
                    continue
                kept[k] = first or self._now.isoformat()
                rep.positions, rep.bills = stored[k][0], set(stored[k][1])
                fetch.run.counts["bills_kept"] += 1
            if kept:
                state[BILLS] = kept
            return list(out.values())

        return Slice(digest, state, build, inventory.keeping(marks))

    def _build(
        self, read: Expenses, named: list[Named], marks: set[str], where: str, raw_id: int,
        fetch: Fetcher,
    ) -> dict[str, Report]:  # fmt: skip
        year = read.year
        blocks = [b for b in read.blocks if _pair(year, b) not in marks]
        clients: dict[str, set[str]] = {}
        for b in read.blocks:
            clients.setdefault(_firm(b.lobbyist), set()).add(_firm(b.principal))
        by_pair: dict[str, list[Named]] = {}
        for line in named:
            by_pair.setdefault(line.pair, []).append(line)
        # Two people of one name with one principal: the statement does not say whose a bill is.
        whose: dict[str, set[str]] = {}
        for b in read.blocks:
            whose.setdefault(_words(b), set()).add(_who(b))
        out: dict[str, Report] = {}
        linked: set[str] = set()
        for b in blocks:
            who, pair = _who(b), _words(b)
            # A firm's pay to its own people: the firm is paid by its clients and reports that.
            firm = clients.get(_firm(b.principal), set()) - {_firm(b.principal)}
            for q, amounts in sorted(b.quarters.items()):
                start, end = _quarter(year, q)
                if start > self._today:
                    fetch.run.counts["quarters_not_begun"] += 1
                    continue
                key = f"{_pair(year, b)}{q}"
                spent = amounts[TOTAL] - amounts[L_COMP] - amounts[L_REIMB]
                rep = out.get(key)
                if rep is None:
                    rep = out[key] = Report(
                        key, f"l-{who}", b.lobbyist, b.principal, start, end, where,
                        compensation=amounts[COMP], expenses=spent, passed_through=bool(firm),
                        raw_id=raw_id,
                    )  # fmt: skip
                else:  # the pair listed in two blocks
                    rep.compensation = (rep.compensation or Decimal(0)) + amounts[COMP]
                    rep.expenses = (rep.expenses or Decimal(0)) + spent
                if pair not in linked and len(whose[pair]) == 1:
                    linked.add(pair)
                    self._name_bills(rep, by_pair.get(pair, []), read.legislature)
        fetch.run.counts["bill_lines_unmatched"] += sum(
            len(found) for pair, found in by_pair.items() if pair not in linked
        )
        return out

    @staticmethod
    def _name_bills(rep: Report, named: list[Named], legislature: int) -> None:
        said = {
            (
                f"{legislature}S{n.special}" if n.special else str(legislature),
                n.bill_type,
                n.number,
                n.position,
            )
            for n in named
        }
        for session, kind, number, position in said:
            rep.positions.append(
                {
                    "session": session,
                    "type": kind,
                    "number": number,
                    "position": position if position != "neutral" else "other",
                    "as_written": position,
                }
            )
            prefix = kind[:2]
            rep.bills.add(f"{prefix}{number}{kind[2:]}")
