"""Texas committee witness lists (K-469, decision 0522).

The Texas Legislative Council publishes the witness list of every committee hearing on a bill on
its anonymous FTP site, the host the bill adapter already reads (`tx_tlo`):

    /bills/<session>/witlistbill/html/<type folder>/<group>/<file>

`<type folder>` is `house_bills`, `senate_joint_resolutions` and so on, `<group>` a hundred bills
(`HB00001_HB00099`), and the file name is the bill and the chamber that heard it: `HB00002H.htm`
is HB 2 in a House committee, `HB00002S.HTM` HB 2 in a Senate committee. One file holds every
hearing of the bill in that chamber: a new date line starts the next one.

Two page formats, one structure. A header (`WITNESS LIST`, the bill, `HOUSE COMMITTEE REPORT` or
`Senate Committee Report`, the committee, the date and time), repeated on every printed page,
then sections: a position (`For :`/`FOR:`, `Against :`, `On :`) under a mode (testifying, then
`Registering, but not testifying:`, then in the Senate `Providing written testimony:`).

Each entry is a person: `Last, First (Organization)` in the House, `Last, First Title (also
providing written testimony) (Organization), City, TX` in the Senate. An entry may wrap over
several paragraphs and a page break, so a section's text is read whole and an entry ends where
its parenthesized groups end (in the Senate, where the city follows). The organization is the
last group that is not the written-testimony note. `(Self)` is an individual; `(Self; Org)` a
person who signed in for an organization, so the organization counts. Several organizations in
one group are split at commas, keeping legal suffixes (`, Inc.`) with their name.

**Names stay here.** The parser returns, for each entry, its position, its mode, and its
organizations or nothing (an individual). The person's name is never returned (rule 11, decision
0522); only the raw page in R2 holds it. Nor is a name a witness typed into the organization: an
office's holder is taken out (`<County> District Attorney - <Name>` becomes `<County> District
Attorney's Office`), and a string whose name cannot be taken out, or that repeats the witness's
own name, makes the entry an individual (`clean_orgs`).
"""

from __future__ import annotations

import html
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.tx_tlo.parse import HOST, LOWER, SESSION, TX, TZ, UPPER
from kestrel_ingest.orgs import normalize_org_name

__all__ = ["HOST", "SESSION", "TX", "TZ"]

SOURCE = "tx-witness"

Position = Literal["pro", "con", "other"]
Mode = Literal["testify", "position_only", "written"]

# The file name's type code -> the bill type Kestrel keys (rule 6).
TYPES = {
    "HB": "HB",
    "HC": "HCR",
    "HJ": "HJR",
    "HR": "HR",
    "SB": "SB",
    "SC": "SCR",
    "SJ": "SJR",
    "SR": "SR",
}
_FILE = re.compile(r"^(HB|HC|HJ|HR|SB|SC|SJ|SR)(\d{5})([HS])\.html?$", re.IGNORECASE)
_GROUP = re.compile(r"^([A-Z]{2})\d{5}_\1\d{5}$")

_MONTHS = (
    "january february march april may june july august september october november december"
).split()
_DATE = re.compile(
    r"^(?P<month>[A-Za-z]+)\s+(?P<day>\d{1,2}),\s*(?P<year>\d{4})"
    r"(?:\s*-\s*(?P<hour>\d{1,2}):(?P<minute>\d{2})\s*(?P<ampm>[AaPp])\.?\s*[Mm]\.?)?"
)
_POSITION = re.compile(r"^(for|against|on)\s*:$", re.IGNORECASE)
_POSITIONS: dict[str, Position] = {"for": "pro", "against": "con", "on": "other"}
_REGISTERING = re.compile(r"^registering,?\s+but\s+not\s+testifying\s*:?$", re.IGNORECASE)
_WRITTEN = re.compile(r"^providing\s+written\s+testimony\s*:?$", re.IGNORECASE)
_REPORT = re.compile(r"^(house|senate)\s+committee\s+report$", re.IGNORECASE)
_NOTE = re.compile(r"^also\s+providing\b", re.IGNORECASE)
_SELF = re.compile(r"^self\s*(?:;\s*(?P<rest>.*))?$", re.IGNORECASE | re.DOTALL)
# A piece after a comma that belongs to the name before it: 'CenterPoint Energy, Inc.'.
_SUFFIXES = {
    "inc", "llc", "lp", "llp", "lllp", "ltd", "co", "corp", "pllc", "pc", "pa", "na", "the",
}  # fmt: skip
_ON_BEHALF = re.compile(r"^on\s+behalf\s+of\s+", re.IGNORECASE)
_PARA = re.compile(r"<p\b[^>]*>(.*?)</p\s*>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_CHARSET = re.compile(rb"charset=[\"']?([A-Za-z0-9_-]+)", re.IGNORECASE)


class NotAWitnessList(ValueError):
    pass


@dataclass(frozen=True)
class FileName:
    """What a witness list file's name says."""

    bill_type: str  # 'HJR'
    number: int  # 1
    chamber_id: str  # the chamber that heard it: 'tx-lower' (H) or 'tx-upper' (S)

    @property
    def bill_id(self) -> str:
        return f"{self.bill_type} {self.number}"


def file_name(name: str) -> FileName | None:
    """'HB00002H.htm' -> HB 2 heard in the House; None for another file."""
    m = _FILE.match(name.rsplit("/", 1)[-1])
    if m is None or int(m[2]) == 0:
        return None
    return FileName(TYPES[m[1].upper()], int(m[2]), LOWER if m[3].upper() == "H" else UPPER)


def is_group(name: str) -> bool:
    """A folder of a hundred bills: 'HB00001_HB00099'."""
    return bool(_GROUP.match(name.rsplit("/", 1)[-1]))


@dataclass(frozen=True)
class Entry:
    """One person on the list, without the person: what they marked, and for whom. An empty
    `orgs` is an individual."""

    position: Position
    mode: Mode
    orgs: tuple[str, ...]


@dataclass(frozen=True)
class Hearing:
    chamber_id: str
    committee: str  # as printed, without a trailing 'Committee': 'Ways & Means'
    starts_at: datetime  # Central time; midnight when the list prints no time
    timed: bool  # False when the list printed a date only
    entries: tuple[Entry, ...]


@dataclass(frozen=True)
class WitnessList:
    bill_id: str  # 'HB 2', as printed on the list
    hearings: tuple[Hearing, ...]
    unplaced: int = 0  # entries before any position header (none in a well-formed list)


@dataclass(frozen=True)
class OrgCount:
    name: str  # the first spelling seen
    normalized: str
    position: Position
    mode: Mode
    people: int  # entries that named the organization


@dataclass(frozen=True)
class Tally:
    orgs: tuple[OrgCount, ...]
    individuals: tuple[tuple[Position, Mode, int], ...]


def tally(hearing: Hearing) -> Tally:
    """Organizations and individuals per (position, mode). An organization named by three
    entries has three people; an entry naming it twice counts once."""
    names: dict[tuple[Position, Mode, str], str] = {}
    people: Counter[tuple[Position, Mode, str]] = Counter()
    individuals: Counter[tuple[Position, Mode]] = Counter()
    for e in hearing.entries:
        if not e.orgs:
            individuals[(e.position, e.mode)] += 1
            continue
        seen: set[str] = set()
        for name in e.orgs:
            norm = normalize_org_name(name)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            key = (e.position, e.mode, norm)
            names.setdefault(key, name)
            people[key] += 1
    orgs = tuple(OrgCount(names[k], k[2], k[0], k[1], people[k]) for k in sorted(names))
    return Tally(orgs, tuple((p, m, n) for (p, m), n in sorted(individuals.items())))


# --- the page ---------------------------------------------------------------------------------


def _decode(body: bytes) -> str:
    m = _CHARSET.search(body[:2000])
    charset = m.group(1).decode("ascii").lower() if m else "utf-8"
    if charset in ("windows-1252", "cp1252", "iso-8859-1", "latin-1", "latin1"):
        return body.decode("cp1252", errors="replace")
    try:
        return body.decode(charset)
    except (LookupError, UnicodeDecodeError):
        return body.decode("cp1252", errors="replace")


def paragraphs(body: bytes) -> list[str]:
    """The text of each paragraph, spaces collapsed, empty ones dropped."""
    out = []
    for raw in _PARA.findall(_decode(body)):
        s = " ".join(html.unescape(_TAG.sub("", _BR.sub(" ", raw))).replace("\xa0", " ").split())
        if s:
            out.append(s)
    return out


def _when(line: str) -> tuple[datetime, bool] | None:
    m = _DATE.match(line)
    if m is None or m["month"].lower() not in _MONTHS:
        return None
    month = _MONTHS.index(m["month"].lower()) + 1
    hour = minute = 0
    if m["hour"] is not None:
        hour = int(m["hour"]) % 12 + (12 if m["ampm"].lower() == "p" else 0)
        minute = int(m["minute"])
    when = datetime(int(m["year"]), month, int(m["day"]), hour, minute, tzinfo=ZoneInfo(TZ))
    return when, m["hour"] is not None


def _committee(line: str) -> str:
    return re.sub(r"\s+committee$", "", line.strip(), flags=re.IGNORECASE).strip()


def _groups(text: str, senate: bool) -> tuple[list[tuple[str, list[str]]], bool]:
    """Each entry's text before its first group (the name, which stays in the parser) and its
    parenthesized groups, in order; and whether the parentheses balanced.

    An entry ends after its last group: in the House, any group not followed by another; in the
    Senate, a group followed by the city (a comma) or the end of the section, so a title with
    parentheses in it stays in its entry."""
    entries: list[tuple[str, list[str]]] = []
    run: list[str] = []
    depth = 0
    start = 0
    end = 0  # where the entry being read began
    prefix = ""
    for i, ch in enumerate(text):
        if ch == "(":
            if depth == 0:
                start = i
                if not run:
                    prefix = text[end:i]
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
            if depth:
                continue
            run.append(text[start + 1 : i])
            rest = text[i + 1 :].lstrip()
            if rest.startswith("("):
                continue
            if senate and rest and not rest.startswith(","):
                continue
            entries.append((prefix, run))
            run = []
            end = i + 1
    if run:
        entries.append((prefix, run))
    return entries, depth == 0


def _split_orgs(text: str) -> tuple[str, ...]:
    """'A, B, Inc., C' -> ('A', 'B, Inc.', 'C'). Commas inside parentheses do not split."""
    parts: list[str] = []
    depth = 0
    cur: list[str] = []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    out: list[str] = []
    for part in (_ON_BEHALF.sub("", " ".join(p.split())) for p in parts):
        if not part:
            continue
        if out and re.sub(r"[^a-z]", "", part.lower()) in _SUFFIXES:
            out[-1] = f"{out[-1]}, {part}"
        else:
            out.append(part)
    # One word that is not an acronym is part of a neighbor: 'Schwartz, Page & Harding, LLP'
    # is one firm, 'City of Garland, Texas' one city. It joins the next piece, or the last one
    # the piece before.
    i = 0
    while len(out) > 1 and i < len(out):
        if " " in out[i] or out[i].isupper() or not out[i][:1].isupper():
            i += 1
        elif i + 1 < len(out):
            out[i : i + 2] = [f"{out[i]}, {out[i + 1]}"]
        else:
            out[i - 1 : i + 1] = [f"{out[i - 1]}, {out[i]}"]
    return tuple(out)


# --- a person's name inside an organization string (rule 11, decision 0522) -------------------
#
# A witness types the organization, and sometimes types an official's name into it: an office
# and its holder ('<County> District Attorney <First Last>', '<First Last> - <Office>'), 'Office
# of <First Last>', or their own name. The name is taken out where a rule can separate it, and
# the office is kept as '<office>'s Office'. Where it cannot be separated, the entry counts as an
# individual and the string is dropped. A firm with a legal suffix ('... LLP') is an organization
# even when it is named after people.

# Offices, longest first so 'County Judge' wins over 'Judge'. Matched as whole words, any case.
_TITLES = sorted(
    """district attorney|criminal district attorney|county attorney|city attorney|attorney general
    |sheriff|judge|county judge|district judge|commissioner|county commissioner|mayor|constable
    |representative|senator|state representative|state senator|comptroller|justice of the peace
    |tax assessor-collector|tax assessor collector|chief of police|police chief|fire chief
    |council member|councilmember|councilman|councilwoman|trustee|superintendent|treasurer
    |county clerk|district clerk|city manager|county manager|governor|lieutenant governor
    |land commissioner|agriculture commissioner|rep.|sen.|da""".replace("\n", "").split("|"),
    key=len,
    reverse=True,
)
_TITLE = re.compile(
    r"(?<![\w-])(" + "|".join(re.escape(" ".join(t.split())) for t in _TITLES) + r")(?![\w-])",
    re.IGNORECASE,
)
_TITLE_WORDS = {w.rstrip(".") for t in _TITLES for w in t.split()} - {"of", "the"}
# Offices that are a jurisdiction in themselves; any other needs one before it ('Harris County').
_STATEWIDE = {
    "attorney general", "comptroller", "governor", "lieutenant governor", "land commissioner",
    "agriculture commissioner",
}  # fmt: skip
# Words that make a run of capitalized words an organization or a place, not a person.
_ORG_WORDS = set(
    """texas tx texan texans county counties city cities town village district districts isd cisd
    school schools education educational university college academy prep association associations
    assoc assn council coalition foundation center centre institute alliance league network
    partnership partners fund trust society union federation chamber commerce commission
    commissioners committee board agency department office offices authority court courts bureau
    services service group company corporation industries holdings homes development energy bank
    church ministry ministries project initiative campaign action impact policy research coop
    co-op police fire water power oil gas health hospital medical care family families children
    youth parents teachers educators workers business businesses retailers realtors builders
    advocates the of and for state states national american international united public accounts
    legislative budget criminal justice houston dallas austin antonio paso worth corpus christi
    harris travis bexar tarrant collin denton hidalgo williamson montgomery galveston nueces lubbock
    el san fort de del la los las north south east west central greater upper lower new
    precinct ward place region regional area metro municipal local rural urban in on at to by our
    my your their we us all every best friends citizens people voters residents""".split()
)
_LEGAL = re.compile(
    r"(?:,?\s+)(?:inc|llc|llp|lllp|lp|ltd|pllc|p\.?\s?c|p\.?\s?a|corp|co)\.?$", re.IGNORECASE
)
_NAME_WORD = re.compile(r"^(?:[A-Z][a-z]+(?:[-'’][A-Z]?[a-z]+)*|[A-Z][a-z]*[A-Z][a-z]+)$")
_INITIAL = re.compile(r"^[A-Z]\.?$")
_NAME_SUFFIX = re.compile(r"^(?:jr|sr|ii|iii|iv)\.?$", re.IGNORECASE)
_DASH = re.compile(r"\s*[–—]\s*|\s+-\s*|\s*-\s+|\s*:\s+")
_OFFICE_OF = re.compile(r"^(?:the\s+)?office\s+of\s+(?:the\s+)?", re.IGNORECASE)
_OFFICE_SUFFIX = re.compile(r"(?:['’]s)?\s+office$", re.IGNORECASE)


class _Person(Exception):
    """An organization string holds a person's name that no rule can take out."""


def _is_name(text: str) -> bool:
    """Shaped like a person's name: 'Jane Placeholder', 'Jane Q. Placeholder Jr.', or
    'Placeholder, Jane'. Two or three names, with initials and a suffix, none an organization
    word or a word of an office."""
    text = text.strip().rstrip(",")
    if text.count(",") == 1:
        last, first = (p.strip() for p in text.split(","))
        text = f"{first} {last}"
    elif "," in text:
        return False
    words = text.split()
    if not 2 <= len(words) <= 5 or re.search(r"['’]s\b", text):
        return False
    full = 0
    for w in words:
        bare = w.rstrip(".")
        if bare.lower() in _ORG_WORDS or bare.lower() in _TITLE_WORDS:
            return False
        if _NAME_WORD.match(bare):
            full += 1
        elif not (_INITIAL.match(w) or _NAME_SUFFIX.match(w)):
            return False
    return 2 <= full <= 3


def _office(office: str) -> str:
    """'Harris County District Attorney' -> "Harris County District Attorney's Office", or
    _Person when the office names no jurisdiction ('Sheriff', 'State Senator')."""
    office = " ".join(office.split()).strip(" ,-")
    found = list(_TITLE.finditer(office))
    if not found:
        raise _Person
    m = found[-1]
    prefix = office[: m.start()].strip(" ,-")
    title = " ".join(m[1].lower().split())
    if m.end() != len(office) or (not prefix and title not in _STATEWIDE):
        raise _Person
    if prefix and _is_name(prefix):
        raise _Person
    return f"{office}'s Office"


def _without_person(piece: str) -> str:
    """One organization string with any person's name taken out; _Person when it cannot be."""
    if _LEGAL.search(piece):
        return piece
    body = piece
    m = _OFFICE_OF.match(body)
    if m is not None:
        body = body[m.end() :]
    elif _OFFICE_SUFFIX.search(body):
        body = _OFFICE_SUFFIX.sub("", body)
    if _is_name(body):
        raise _Person  # 'Jane Placeholder', 'Office of Jane Placeholder', "...'s Office"
    # '<Office> - <Name>' or '<Name> - <Office>'.
    parts = [p for p in _DASH.split(body) if p.strip()]
    if len(parts) > 1 and any(_is_name(p) for p in parts):
        rest = [p for p in parts if not _is_name(p)]
        if len(rest) != 1:
            raise _Person
        return _office(rest[0]) if _TITLE.search(rest[0]) else _clean_org(rest[0])
    # '<Office> <Name>': an office title followed by a name.
    for t in _TITLE.finditer(body):
        tail = body[t.end() :]
        if _is_name(tail):
            return _office(body[: t.end()])
    return _clean_org(piece)


def _clean_org(text: str) -> str:
    """An organization string with no separable name left. A capitalized run next to an office
    that could be a name (an office before or after two name-like words) is not separable."""
    for t in _TITLE.finditer(text):
        if _name_run(text[t.end() :].split()) >= 2:
            raise _Person
        if _name_run(text[: t.start()].split()[::-1]) >= 2:
            raise _Person
    return text


def _name_run(words: list[str]) -> int:
    """How many of `words`, from the first, could be part of a person's name."""
    n = 0
    for w in words:
        bare = w.rstrip(".,")
        if bare.lower() in _ORG_WORDS or bare.lower() in _TITLE_WORDS:
            break
        if not (_NAME_WORD.match(bare) or _INITIAL.match(w)):
            break
        n += 1
    return n


def _witness_name(prefix: str) -> tuple[str, str] | None:
    """The witness's own (last, first) from the text before an entry's first group, so an
    organization that repeats it is caught. Never returned from the parser."""
    prefix = re.sub(r"^\s*,\s*[^,()]+,\s*[A-Z]{2}\b", "", prefix)
    m = re.search(r"([A-Z][\w'’.-]+(?:\s+[A-Z][\w'’.-]+)?),\s+([A-Z][\w'’.]+)", prefix)
    return (m[1], m[2]) if m else None


def _contains_name(org: str, name: tuple[str, str] | None) -> bool:
    if name is None:
        return False
    low = org.lower()
    return all(re.search(rf"(?<!\w){re.escape(p.lower())}(?!\w)", low) for p in name)


def clean_orgs(orgs: tuple[str, ...], witness: tuple[str, str] | None = None) -> tuple[str, ...]:
    """The organizations with every person's name taken out, or () (an individual) when a name
    cannot be separated from one of them."""
    items = list(orgs)
    # '<First Last>, <Office>' was split at the comma: the name goes, the office stays.
    i = 0
    while i < len(items):
        if _is_name(items[i]) and not _LEGAL.search(items[i]):
            near = [j for j in (i + 1, i - 1) if 0 <= j < len(items) and _TITLE.search(items[j])]
            if near:
                j = near[0]
                try:
                    items[j] = _office(items[j])
                except _Person:
                    return ()
                del items[i]
                continue
        i += 1
    out: list[str] = []
    try:
        for piece in items:
            if _contains_name(piece, witness) and not _LEGAL.search(piece):
                raise _Person
            cleaned = _without_person(piece)
            if cleaned not in out:
                out.append(cleaned)
    except _Person:
        return ()
    return tuple(out)


def entry_orgs(groups: list[str], witness: tuple[str, str] | None = None) -> tuple[str, ...]:
    """An entry's organizations from its groups; () for an individual."""
    useful = [" ".join(g.split()) for g in groups]
    useful = [g for g in useful if g and not _NOTE.match(g)]
    if not useful:
        return ()
    m = _SELF.match(useful[-1])
    if m is not None:
        rest = (m["rest"] or "").strip()
        return clean_orgs(_split_orgs(rest), witness) if rest else ()
    return clean_orgs(_split_orgs(useful[-1]), witness)


class _Reader:
    """The state of one pass over a list's paragraphs."""

    def __init__(self, bill_id: str) -> None:
        self.bill_id = bill_id
        self.hearings: list[Hearing] = []
        self.chamber: str | None = None
        self.committee: str | None = None
        self.current: tuple[str, str, datetime, bool] | None = None
        self.entries: list[Entry] = []
        self.position: Position | None = None
        self.mode: Mode = "testify"
        self.buf: list[str] = []
        self.unplaced = 0
        self.expect = ""  # the page header line that comes next

    def flush(self) -> None:
        if not self.buf:
            return
        text = " ".join(self.buf)
        self.buf.clear()
        found, balanced = _groups(text, self.chamber == UPPER)
        if not balanced:
            raise NotAWitnessList(f"{self.bill_id}: unbalanced parentheses in a section")
        for prefix, groups in found:
            if self.position is None or self.current is None:
                self.unplaced += 1
                continue
            orgs = entry_orgs(groups, _witness_name(prefix))
            self.entries.append(Entry(self.position, self.mode, orgs))

    def close(self) -> None:
        self.flush()
        if self.current is not None:
            chamber, committee, starts_at, timed = self.current
            self.hearings.append(Hearing(chamber, committee, starts_at, timed, tuple(self.entries)))
        self.entries.clear()

    def header(self, line: str) -> bool:
        """Takes a line of the page header; False for any other line."""
        if line.upper() == "WITNESS LIST":
            self.expect = "bill"
            return True
        if self.expect == "bill":
            self.expect = "report"
            if line == self.bill_id:
                return True
        if self.expect == "report":
            self.expect = ""
            m = _REPORT.match(line)
            if m is not None:
                self.chamber = LOWER if m[1].lower() == "house" else UPPER
                self.expect = "committee"
                return True
        if self.expect == "committee":
            self.expect = ""
            self.committee = _committee(line)
            return True
        return line.isdigit()  # a page number

    def line(self, line: str) -> None:
        if self.header(line):
            return
        when = _when(line)
        if when is not None:
            if self.current is not None and self.current[2] == when[0]:
                return  # the same hearing's date, printed again
            if self.chamber is None or self.committee is None:
                raise NotAWitnessList(f"{self.bill_id}: a date before the committee")
            self.close()
            self.current = (self.chamber, self.committee, when[0], when[1])
            self.position, self.mode = None, "testify"
            return
        m = _POSITION.match(line)
        if m is not None:
            self.flush()
            self.position = _POSITIONS[m[1].lower()]
        elif _REGISTERING.match(line):
            self.flush()
            self.position, self.mode = None, "position_only"
        elif _WRITTEN.match(line):
            self.flush()
            self.position, self.mode = None, "written"
        else:
            self.buf.append(line)


def parse_witness_list(body: bytes) -> WitnessList:
    """Every hearing on one witness list, with its entries reduced to positions, modes and
    organizations."""
    paras = paragraphs(body)
    if len(paras) < 2 or paras[0].upper() != "WITNESS LIST":
        raise NotAWitnessList("no WITNESS LIST heading")
    reader = _Reader(paras[1])
    for line in paras:
        reader.line(line)
    reader.close()
    if not reader.hearings:
        raise NotAWitnessList(f"{reader.bill_id}: no hearing date")
    return WitnessList(reader.bill_id, tuple(reader.hearings), reader.unplaced)
