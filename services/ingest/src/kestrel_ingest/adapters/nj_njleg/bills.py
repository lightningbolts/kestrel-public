"""New Jersey bills and their history from the legislature's text database (K-117).

The legislature rebuilds its bill database each hour and publishes it twice in one folder,
`https://pub.njleg.gov/leg-databases/<year>data/`: `DB<year>.zip` (one 911 MB Access file,
175 MB zipped) and `DB<year>_TEXT.zip` (the same tables as CSV text, 1.5 MB zipped). Both carry
the same Last-Modified. This module reads the text zip; `<year>` is the first year of the
Legislature (2026 for the 222nd), and the one file covers both years.

Tables read (each a CSV with a header row; `BillType` is padded with spaces):

* `MAINBILL.TXT`: one row a bill. Synopsis (the title), Abstract, IntroDate, EffectiveDate,
  PamphletLaw and ChapterLaw (the session law), and the status codes.
* `BILLHIST.TXT`: the history, one row an action: Sequence, DateAction, Action (a code such as
  `INT 1RA REF ATR`), Comment (a vote tally, a mover, a chapter law), House (A, S, or G for the
  Governor).
* `BILLSPON.TXT`: sponsors. Type P is a prime sponsor, C a cosponsor; Status W is withdrawn.
* `BILLWP.TXT`: documents. The bill texts (DocType I, R, RS, ACS, SCS, PL) are versions; the
  statements, fiscal estimates, and messages are not.
* `BILLSUBJ.TXT`: subject headings.
* `COMMITTEE.TXT`: committee codes, names, and houses, for the referral actions.
* `ROSTER.TXT`: the members, for a sponsor's chamber.

An action's description is the legislature's own wording, the one its bill pages show (the
`billHistory` API): a fixed expansion of the code, then the comment. `ACTION_CODES` holds every
code in the 2026 file; the tests check each expansion against the site's own text for the
recorded bills. A code not listed keeps its raw text and gets no classification, and the
runner counts it. Dates are the legislature's own, Eastern (rule 7).
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime

from kestrel_ingest.adapters.nj_njleg.parse import BILL_TYPES, CHAMBER_ID, session_years
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    FiscalLinkSnap,
    SponsorSnap,
    VersionSnap,
)

SOURCE = "nj-njleg-bills"  # ingest.runs.adapter, ingest.cursors.adapter, raw object source
NJ = jurisdiction_id(BY_ABBR["nj"])
DATABASES = "https://pub.njleg.gov/leg-databases"
DOCUMENTS = "https://pub.njleg.gov/Bills"
TABLES = ("MAINBILL", "BILLHIST", "BILLSPON", "BILLWP", "BILLSUBJ", "COMMITTEE", "ROSTER")


def text_zip_url(identifier: str) -> str:
    """The text database of a Legislature ('222' -> .../2026data/DB2026_TEXT.zip)."""
    year = session_years(identifier)[0]
    return f"{DATABASES}/{year}data/DB{year}_TEXT.zip"


def session_of(year: int) -> str:
    """The Legislature sitting in a calendar year (2026 and 2027 -> '222')."""
    return str(222 + (year - 2026) // 2)


# --- action codes ------------------------------------------------------------------------------

C = "{committee}"  # the committee the code names, as "Assembly Budget Committee"

# (pattern, expansion, classifications). A pattern is the code with its spaces collapsed; a
# committee code in it is written <C>. The expansions are the legislature's own (the bill
# pages' history); the classifications are Open Civic Data's, which the stage machine reads.
_CODES: tuple[tuple[str, str, tuple[ActionClass, ...]], ...] = (
    ("INT 1RA REF <C>", f"Introduced, Referred to {C}", ("introduction", "referral-committee")),
    (
        "INT 1RS REF <C>",
        f"Introduced in the Senate, Referred to {C}",
        ("introduction", "referral-committee"),
    ),
    (
        "INT 1RA AWR 2RA",
        "Introduced, 1st Reading without Reference, 2nd Reading",
        ("introduction", "reading-1", "reading-2"),
    ),
    (
        "INT 1RS SWR 2RS",
        "Introduced, 1st Reading without Reference, 2nd Reading",
        ("introduction", "reading-1", "reading-2"),
    ),
    ("REF <C>", f"Referred to {C}", ("referral-committee",)),
    ("TRANS <C>", f"Transferred to {C}", ("referral-committee",)),
    ("RCM <C>", f"Recommitted to {C}", ("referral-committee",)),
    (
        "R/A REF <C>",
        f"Received in the Assembly, Referred to {C}",
        ("receipt", "referral-committee"),
    ),
    ("R/S REF <C>", f"Received in the Senate, Referred to {C}", ("receipt", "referral-committee")),
    (
        "R/A AWR 2RA",
        "Received in the Assembly without Reference, 2nd Reading",
        ("receipt", "reading-2"),
    ),
    (
        "R/S SWR 2RS",
        "Received in the Senate without Reference, 2nd Reading",
        ("receipt", "reading-2"),
    ),
    ("R/A 2RAC", "Received in the Assembly, 2nd Reading on Concurrence", ("receipt", "reading-2")),
    ("R/S 2RSC", "Received in the Senate, 2nd Reading on Concurrence", ("receipt", "reading-2")),
    ("REP 2RA", "Reported out of Assembly Committee, 2nd Reading", ("committee-passage",)),
    ("REP 2RS", "Reported from Senate Committee, 2nd Reading", ("committee-passage",)),
    (
        "REP/ACA 2RA",
        "Reported out of Assembly Comm. with Amendments, 2nd Reading",
        ("committee-passage",),
    ),
    (
        "REP/SCA 2RS",
        "Reported from Senate Committee with Amendments, 2nd Reading",
        ("committee-passage",),
    ),
    (
        "REP/ACS 2RA",
        "Reported from Assembly Comm. as a Substitute, 2nd Reading",
        ("committee-passage",),
    ),
    (
        "REP/SCS 2RS",
        "Reported from Senate Committee as a Substitute, 2nd Reading",
        ("committee-passage",),
    ),
    (
        "REP REF <C>",
        f"Reported and Referred to {C}",
        ("committee-passage", "referral-committee"),
    ),
    (
        "REP/ACA REF <C>",
        f"Reported out of Asm. Comm. with Amendments, and Referred to {C}",
        ("committee-passage", "referral-committee"),
    ),
    (
        "REP/ACS REF <C>",
        f"Reported as an Assembly Committee Substitute and Referred to {C}",
        ("committee-passage", "referral-committee"),
    ),
    ("2RA", "2nd Reading in the Assembly", ("reading-2",)),
    ("2RS", "2nd Reading in the Senate", ("reading-2",)),
    (
        "2RSG",
        "2nd Reading in the Senate on Concur. w/Governor's Recommend.",
        ("reading-2",),
    ),
    ("AA 2RA", "Assembly Floor Amendment Passed", ("amendment-passage",)),
    ("SA 2RS", "Senate Amendment", ("amendment-passage",)),
    ("PA", "Passed by the Assembly", ("passage",)),
    ("PS", "Passed by the Senate", ("passage",)),
    ("PA PBH", "Passed Assembly (Passed Both Houses)", ("passage",)),
    ("PS PBH", "Passed Senate (Passed Both Houses)", ("passage",)),
    ("PA FILE", "Resolution Passed Assembly", ("passage",)),
    ("PS FILE", "Resolution Passed Senate", ("passage",)),
    ("RCON/V", "Reconsidered Vote", ("reconsideration",)),
    ("MOTION", "Motion", ()),
    ("SUB FOR", "Substituted for", ("substitution",)),
    ("SUB BY", "Substituted by", ("substitution",)),
    ("COMB/W", "Combined with", ()),
    ("W", "Withdrawn from Consideration", ("withdrawal",)),
    ("WITHDRAWN APP", "Withdrawn Because Approved", ("withdrawal",)),
    ("ASM COPY ON DESK", "Concurrent Resolution Placed on Desk in Assembly", ()),
    ("SEN COPY ON DESK", "Concurrent Resolution Placed on Desk in Senate", ()),
    ("FSS", "Filed with Secretary of State", ()),
    # Approval with a chapter law is the bill becoming law.
    ("APP", "Approved", ("executive-signature", "became-law")),
    (
        "APP W/LIV",
        "Approved With Line Item Veto",
        ("executive-signature", "executive-veto-line-item", "became-law"),
    ),
    ("AV R/S", "Absolute Veto, Received in the Senate", ("executive-veto",)),
    ("AV R/A", "Absolute Veto, Received in the Assembly", ("executive-veto",)),
    # A conditional veto returns the bill with the Governor's recommendations; the houses can
    # concur and pass it again, and it goes back to the Governor. It is not a final veto, so it
    # has no veto class (decision 0234).
    ("CV R/S", "Conditional Veto, Received in the Senate", ()),
    ("CV R/A", "Conditional Veto, Received in the Assembly", ()),
)
ACTION_CODES: dict[str, tuple[str, tuple[ActionClass, ...]]] = {p: (e, c) for p, e, c in _CODES}


@dataclass(frozen=True)
class Committee:
    code: str
    name: str  # 'Transportation and Independent Authorities'
    house: str  # 'A' or 'S'

    @property
    def full_name(self) -> str:  # as the history prints it
        house = {"A": "Assembly", "S": "Senate"}.get(self.house, "")
        return " ".join(p for p in (house, self.name, "Committee") if p)


@dataclass(frozen=True)
class Action:
    description: str
    classification: tuple[ActionClass, ...]
    committee: Committee | None
    known: bool


def expand(code: str, comment: str, committees: dict[str, Committee]) -> Action:
    """One history row's description, as the legislature's bill pages print it."""
    words = code.split()
    committee = None
    shape = list(words)
    # The committee is the last word ('INT 1RA REF ATR'), except in the desk copies, whose
    # first word ('SEN') is also a committee code.
    if len(words) > 1 and words[-1] in committees and " ".join(words) not in ACTION_CODES:
        committee = committees[words[-1]]
        shape[-1] = "<C>"
    found = ACTION_CODES.get(" ".join(shape))
    if found is None:
        text = " ".join(words)
        return Action(" ".join(p for p in (text, comment) if p), (), None, False)
    template, classes = found
    text = template.format(committee=committee.full_name if committee else "")
    return Action(" ".join(p for p in (text, comment) if p), classes, committee, True)


# --- versions ----------------------------------------------------------------------------------

_VERSION_LABELS = {
    "I": "Introduced",
    "ACS": "Assembly Committee Substitute",
    "SCS": "Senate Committee Substitute",
    "PL": "Chapter law",
}
_DATE_IN_COMMENT = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2})\b")


def _version_label(doc_type: str, reprint: str, comment: str) -> str | None:
    if doc_type in _VERSION_LABELS:
        return _VERSION_LABELS[doc_type]
    if doc_type in ("R", "RS") and reprint.strip().isdigit():
        n = int(reprint)
        return f"Reprint {n}" if doc_type == "R" else f"Substitute, reprint {n}"
    return None  # statements, fiscal estimates, messages: documents, not versions


def fiscal_link(year: int, d: dict[str, str]) -> FiscalLinkSnap | None:
    """A BILLWP row of DocType FE, an Office of Legislative Services fiscal estimate, as a link
    (decision 0517); None for any other row. Its comment reads '8/7/26; as introduced': the date
    and the version the estimate costs."""
    if d["DocType"].strip() != "FE" or not d["Document"].strip():
        return None
    key, url = document_url(year, d["Document"].strip())
    comment = " ".join(d["Comment"].split())
    m = _DATE_IN_COMMENT.search(comment)
    on = date(2000 + int(m[3]), int(m[1]), int(m[2])) if m else None
    costed = comment.split(";", 1)[1].strip() if ";" in comment else ""
    return FiscalLinkSnap(
        source="nj-ols",
        source_key=f"{year}/{key}",
        title=f"Fiscal estimate, {costed}" if costed else "Fiscal estimate",
        url=url,
        version_key=costed or None,
        published_on=on,
    )


def document_url(year: int, document: str) -> tuple[str, str]:
    """('A0500/101_I1', the HTML URL) for a BILLWP path
    '\\\\NJOLS7\\LEGAPPS$\\2026BILL\\A0500\\101_I1.DOCX'."""
    parts = document.replace("/", "\\").split("\\")
    folder, name = parts[-2], parts[-1]
    stem = name.rsplit(".", 1)[0]
    return f"{folder}/{stem}", f"{DOCUMENTS}/{year}/{folder}/{stem}.HTM"


# --- tables ------------------------------------------------------------------------------------


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def read_tables(body: bytes) -> dict[str, list[dict[str, str]]]:
    """The tables this module reads, by name. A missing table or column is an error: the file's
    shape changed, and nothing should be written from it."""
    out: dict[str, list[dict[str, str]]] = {}
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names = {n.upper().rsplit(".", 1)[0]: n for n in z.namelist()}
        for table in TABLES:
            if table not in names:
                raise ValueError(f"the New Jersey text database has no {table}.TXT")
            reader = csv.DictReader(io.StringIO(_decode(z.read(names[table])), newline=""))
            missing = set(_COLUMNS[table]) - set(reader.fieldnames or ())
            if missing:
                raise ValueError(f"{table}.TXT lacks {', '.join(sorted(missing))}")
            out[table] = [{k: (v or "") for k, v in row.items() if k} for row in reader]
    return out


_COLUMNS = {
    "MAINBILL": (
        "BillType",
        "BillNumber",
        "IntroDate",
        "Synopsis",
        "Abstract",
        "EffectiveDate",
        "PamphletLaw",
        "ChapterLaw",
    ),
    "BILLHIST": ("BillType", "BillNumber", "Sequence", "DateAction", "Action", "Comment", "House"),
    "BILLSPON": ("BillType", "BillNumber", "Sequence", "Sponsor", "Type", "Status"),
    "BILLWP": ("BillType", "BillNumber", "Document", "DocType", "ReprintNum", "Comment"),
    "BILLSUBJ": ("BillType", "BillNumber", "SubjectKey"),
    "COMMITTEE": ("Code", "Description", "House"),
    "ROSTER": ("House", "LastName", "Firstname"),
}


def tables_sha256(body: bytes) -> str:
    """A hash of the tables this module reads, so a rebuild that changes only another table
    (the members' biographies, the agendas) counts as no change."""
    h = hashlib.sha256()
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names = {n.upper().rsplit(".", 1)[0]: n for n in z.namelist()}
        for table in TABLES:
            h.update(table.encode() + b"\0")
            if table in names:
                h.update(z.read(names[table]))
    return h.hexdigest()


def _date(raw: str) -> date | None:
    raw = raw.strip()
    if not raw:
        return None
    return datetime.strptime(raw.split()[0], "%m/%d/%Y").date()


def _key(row: dict[str, str]) -> tuple[str, int] | None:
    bill_type = row["BillType"].strip().upper()
    number = row["BillNumber"].strip()
    if bill_type not in BILL_TYPES or not number.isdigit():
        return None
    return bill_type, int(number)


def _group(rows: Iterable[dict[str, str]]) -> dict[tuple[str, int], list[dict[str, str]]]:
    out: dict[tuple[str, int], list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        key = _key(row)
        if key is not None:
            out[key].append(row)
    return out


def _classification(bill_type: str) -> tuple[str, ...]:
    suffix = bill_type[1:]
    return (
        {"": "bill", "R": "resolution", "JR": "joint resolution"}.get(suffix)
        or "concurrent resolution",
    )


def _seq(row: dict[str, str]) -> int:
    s = row.get("Sequence", "").strip()
    return int(s) if s.isdigit() else 0


@dataclass
class Parsed:
    bills: list[BillSnapshot]
    unknown_codes: dict[str, int]  # action codes ACTION_CODES lacks, and how many rows


def parse_text_zip(body: bytes, identifier: str) -> Parsed:
    """Every bill of one Legislature's text database, in file order."""
    tables = read_tables(body)
    year = session_years(identifier)[0]
    committees = {
        r["Code"].strip(): Committee(
            r["Code"].strip(), r["Description"].strip(), r["House"].strip()
        )
        for r in tables["COMMITTEE"]
        if r["Code"].strip()
    }
    chambers: dict[str, set[str]] = defaultdict(set)  # 'Last, First' -> houses
    for r in tables["ROSTER"]:
        name = f"{r['LastName'].strip()}, {r['Firstname'].strip()}"
        if r["House"].strip() in CHAMBER_ID:
            chambers[name].add(CHAMBER_ID[r["House"].strip()])
    history = _group(tables["BILLHIST"])
    sponsors = _group(tables["BILLSPON"])
    documents = _group(tables["BILLWP"])
    subjects = _group(tables["BILLSUBJ"])
    unknown: dict[str, int] = defaultdict(int)
    bills: list[BillSnapshot] = []
    for row in tables["MAINBILL"]:
        key = _key(row)
        if key is None or not row["Synopsis"].strip():
            continue
        bill_type, number = key
        actions: list[ActionSnap] = []
        for h in sorted(history.get(key, []), key=_seq):
            acted_on = _date(h["DateAction"])
            if acted_on is None:
                continue
            code = " ".join(h["Action"].split())
            act = expand(code, " ".join(h["Comment"].split()), committees)
            if not act.known:
                unknown[code] += 1
            house = h["House"].strip()
            actions.append(
                ActionSnap(
                    acted_on=acted_on,
                    chamber_id=CHAMBER_ID.get(house),
                    actor="executive" if house == "G" else "chamber",
                    description=act.description,
                    classification=act.classification,
                    committee_ref=act.committee.name if act.committee else None,
                )
            )
        versions: list[VersionSnap] = []
        for d in documents.get(key, []):
            label = _version_label(d["DocType"].strip(), d["ReprintNum"], d["Comment"])
            if label is None or not d["Document"].strip():
                continue
            version_key, url = document_url(year, d["Document"].strip())
            if d["DocType"].strip() == "I":
                on = _date(row["IntroDate"])
            elif d["DocType"].strip() == "PL":
                on = _date(row.get("GovernorDateOfAction", ""))
            else:
                m = _DATE_IN_COMMENT.search(d["Comment"])
                on = date(2000 + int(m[3]), int(m[1]), int(m[2])) if m else None
            if d["DocType"].strip() == "PL":
                law = f"P.L.{row['PamphletLaw'].strip()}, c.{row['ChapterLaw'].strip()}"
                label = law if row["ChapterLaw"].strip() else label
            versions.append(
                VersionSnap(
                    source_version_key=version_key,
                    version_label=label,
                    note=" ".join(d["Comment"].split()) or None,
                    version_date=on,
                    url=url,
                    media_type="text/html",
                )
            )
        versions.sort(key=lambda v: (v.version_date or date.max, v.source_version_key))
        people: list[SponsorSnap] = []
        for s in sorted(sponsors.get(key, []), key=_seq):
            if s["Status"].strip().upper() == "W":
                continue  # withdrawn
            name = " ".join(s["Sponsor"].split())
            if not name:
                continue
            seats = chambers.get(name, set())
            people.append(
                SponsorSnap(
                    name_raw=name,
                    kind="primary" if s["Type"].strip().upper() == "P" else "cosponsor",
                    ordinal=len(people) + 1,
                    chamber_id=next(iter(seats)) if len(seats) == 1 else None,
                )
            )
        cite = None
        if row["PamphletLaw"].strip() and row["ChapterLaw"].strip():
            cite = f"P.L.{row['PamphletLaw'].strip()}, c.{row['ChapterLaw'].strip()}"
        bills.append(
            BillSnapshot(
                source=SOURCE,
                source_key=f"{identifier}/{bill_type}{number}",
                jurisdiction_id=NJ,
                session_identifier=identifier,
                bill_type=bill_type,
                base_number=number,
                identifier=f"{bill_type} {number}",
                origin_chamber_id=CHAMBER_ID[bill_type[0]],
                title=" ".join(row["Synopsis"].split()),
                short_title=" ".join(row["Abstract"].split()) or None,
                classification=_classification(bill_type),
                subjects=tuple(
                    dict.fromkeys(
                        " ".join(s["SubjectKey"].split())
                        for s in subjects.get(key, [])
                        if s["SubjectKey"].strip()
                    )
                ),
                introduced_on=_date(row["IntroDate"]),
                effective_on=_date(row["EffectiveDate"]),
                session_law_cite=cite,
                actions=tuple(actions),
                versions=tuple(versions),
                sponsors=tuple(people),
                fiscal_links=tuple(
                    f for f in (fiscal_link(year, d) for d in documents.get(key, [])) if f
                ),
                simple_resolution=bill_type in ("AR", "SR"),
            )
        )
    return Parsed(bills, dict(unknown))
