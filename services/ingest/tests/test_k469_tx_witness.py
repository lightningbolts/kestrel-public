"""K-469: Texas committee witness lists (decision 0522).

The lists were recorded once from `ftp.legis.state.tx.us/bills/89R/witlistbill/html`
(fixtures/tx_witness), with the folder listings that name them, and are served here by an
in-memory FTP server through the real `FtpClient`. No test calls the TLC (rule 14).

The recorded pages are public and name the people who signed in; decision 0522 keeps such pages
raw only. Nothing here names a person: the tests assert on organizations and counts, and the
no-name test finds the people's names in the raw text by their shape, never by spelling them.

The schema guard at the end fails when a testimony table gains a column that could hold a
person's name (rule 11, required by the owner with decision 0522).
"""

from __future__ import annotations

import ftplib
import gzip
import hashlib
import os
import re
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from fast.kit import FakeFtp, count, run_events, run_kind
from kestrel_ingest.adapters.tx_tlo.text import entries
from kestrel_ingest.adapters.tx_witness import live
from kestrel_ingest.adapters.tx_witness.parse import (
    SOURCE,
    TX,
    entry_orgs,
    file_name,
    paragraphs,
    parse_witness_list,
    tally,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import FtpClient
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "tx_witness"
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
UA = "Kestrel/test (+https://k.example/bot; bot@k.example)"
NOW = datetime(2026, 12, 4, 18, 0, tzinfo=UTC)
ROOT = "/bills/89R/witlistbill/html"
# Each recorded group, its recorded listing, and the lists recorded from it.
GROUPS = {
    "house_bills/HB00001_HB00099": (
        "l-hb00.txt",
        ["HB00002H.htm", "HB00002S.HTM", "HB00004S.HTM", "HB00006H.htm", "HB00008H.htm",
         "HB00075S.HTM"],
    ),
    "house_joint_resolutions/HJ00001_HJ00099": ("l-hj0.txt", ["HJ00001S.HTM"]),
    "house_resolutions/HR00001_HR00099": ("l-hr0.txt", ["HR00051H.htm"]),
    "senate_bills/SB03000_SB03099": ("l-sb30.txt", ["SB03016S.HTM", "SB03039H.htm"]),
}  # fmt: skip
BILLS = ["HB 2", "HB 4", "HB 6", "HB 8", "HB 75", "HJR 1", "HR 51", "SB 3016", "SB 3039"]


def raw(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


# --- the parser --------------------------------------------------------------------------------


def people(name: str) -> list[dict[str, Any]]:
    """Per hearing: (position, mode) -> people for organizations, and -> individuals."""
    out = []
    for h in parse_witness_list(raw(name)).hearings:
        t = tally(h)
        orgs: Counter[tuple[str, str]] = Counter()
        for o in t.orgs:
            orgs[(o.position, o.mode)] += o.people
        out.append(
            {
                "when": h.starts_at.isoformat(),
                "committee": h.committee,
                "entries": len(h.entries),
                "orgs": dict(orgs),
                "individuals": {(p, m): n for p, m, n in t.individuals},
            }
        )
    return out


def test_house_list_with_registering_sections_and_a_three_organization_entry() -> None:
    (h,) = people("HB00008H.htm")
    assert h == {
        "when": "2025-03-03T10:00:00-06:00",
        "committee": "Ways & Means",
        "entries": 21,
        "orgs": {
            ("pro", "testify"): 10,
            ("con", "testify"): 1,
            ("pro", "position_only"): 10,
            ("other", "position_only"): 1,
        },
        "individuals": {("pro", "position_only"): 1},
    }
    (hearing,) = parse_witness_list(raw("HB00008H.htm")).hearings
    # An entry that wraps over two paragraphs names three organizations.
    assert ("Texas Oil & Gas Association", "Texas Chemistry Council",
            "Texas Association of Manufacturers") in [e.orgs for e in hearing.entries]  # fmt: skip
    # '(Self; Org)' signs in for the organization; a legal suffix stays with its name.
    names = {o.name for o in tally(hearing).orgs}
    assert {"Texans for Fiscal Responsibility", "CenterPoint Energy, Inc.", "Every Texan"} <= names
    tff = [o for o in tally(hearing).orgs if o.normalized == "texans for fiscal responsibility"]
    assert [(o.position, o.mode, o.people) for o in tff] == [("pro", "testify", 2)]


def test_a_house_list_with_two_hearings_over_four_pages() -> None:
    first, second = people("HB00002H.htm")
    assert (first["when"], second["when"]) == (
        "2025-03-04T08:00:00-06:00",
        "2025-03-06T08:00:00-06:00",
    )
    assert first["committee"] == second["committee"] == "Public Education"
    assert first["entries"] + second["entries"] == 193  # every parenthesized entry on the pages
    assert first["individuals"] == {
        ("pro", "testify"): 1,
        ("other", "testify"): 1,
        ("pro", "position_only"): 16,
        ("con", "position_only"): 7,
        ("other", "position_only"): 4,
    }
    assert second["orgs"] == {
        ("pro", "testify"): 13,
        ("con", "testify"): 1,
        ("other", "testify"): 22,
        ("pro", "position_only"): 13,
        ("con", "position_only"): 1,
        ("other", "position_only"): 3,
    }


def test_senate_list_with_written_testimony_and_wrapped_entries() -> None:
    (h,) = people("HB00004S.HTM")
    assert h == {
        "when": "2025-05-22T09:45:00-05:00",
        "committee": "Education K-16",
        "entries": 37,
        "orgs": {
            ("pro", "testify"): 4,
            ("other", "testify"): 4,
            ("pro", "position_only"): 6,
            ("con", "position_only"): 1,
            ("other", "position_only"): 9,
            ("other", "written"): 1,
        },
        "individuals": {
            ("pro", "testify"): 1,
            ("other", "testify"): 1,
            ("pro", "position_only"): 2,
            ("other", "position_only"): 8,
        },
    }
    (hearing,) = parse_witness_list(raw("HB00004S.HTM")).hearings
    names = {o.name for o in tally(hearing).orgs}
    # A title before the organization and the written-testimony note are not organizations; a
    # nested parenthesis stays in the name.
    assert "Texas Center for School Accountability" in names
    assert "Texas Council of Administrators of Special Education (TCASE)" in names
    assert not any("also providing" in n.lower() for n in names)


def test_senate_list_over_two_pages_with_three_modes() -> None:
    (h,) = people("SB03016S.HTM")
    assert h["entries"] == 47
    assert h["orgs"] == {
        ("pro", "testify"): 4,
        ("con", "testify"): 4,
        ("pro", "position_only"): 14,
        ("con", "position_only"): 17,
        ("con", "written"): 7,
    }
    assert h["individuals"] == {("pro", "testify"): 1, ("pro", "position_only"): 1}
    (hearing,) = parse_witness_list(raw("SB03016S.HTM")).hearings
    names = {o.name for o in tally(hearing).orgs}
    # One word that is not an acronym belongs to its neighbor: a firm, a city and its state.
    assert {"Schwartz, Page & Harding, LLP", "City of Garland, Texas"} <= names
    assert "Texas" not in names


@pytest.mark.parametrize(
    ("name", "bill", "committee", "when", "entries", "orgs", "individuals"),
    [
        ("HB00002S.HTM", "HB 2", "Education K-16", "2025-05-15T09:00:00-05:00", 161, 85, 77),
        ("HB00006H.htm", "HB 6", "Public Education", "2025-03-18T08:00:00-05:00", 128, 82, 47),
        ("HB00075S.HTM", "HB 75", "Criminal Justice", "2025-05-22T14:00:00-05:00", 1, 1, 0),
        ("HJ00001S.HTM", "HJR 1", "Local Government", "2025-05-05T10:00:00-05:00", 18, 19, 1),
        ("HR00051H.htm", "HR 51", "State Affairs", "2025-03-19T08:00:00-05:00", 4, 0, 4),
        ("SB03039H.htm", "SB 3039", "Higher Education", "2025-05-13T08:00:00-05:00", 4, 3, 1),
    ],
)
def test_each_recorded_list(
    name: str, bill: str, committee: str, when: str, entries: int, orgs: int, individuals: int
) -> None:
    wl = parse_witness_list(raw(name))
    assert wl.bill_id == bill and wl.unplaced == 0
    (h,) = people(name)
    assert (h["committee"], h["when"], h["entries"]) == (committee, when, entries)
    assert sum(h["orgs"].values()) == orgs
    assert sum(h["individuals"].values()) == individuals


def test_the_file_name_is_the_bill_and_the_chamber_that_heard_it() -> None:
    hjr = file_name("HJ00001S.HTM")
    assert hjr is not None and (hjr.bill_id, hjr.chamber_id) == ("HJR 1", "tx-upper")
    sb = file_name("SB03039H.htm")
    assert sb is not None and (sb.bill_id, sb.chamber_id) == ("SB 3039", "tx-lower")
    assert file_name("Acceptable_Use_FTP_Public_Site.txt") is None


def _names_in(body: bytes) -> set[str]:
    """Every 'Last, First' that starts an entry, found by its shape: the words before an
    entry's first parenthesis."""
    text = " ".join(paragraphs(body))
    found = set()
    for m in re.finditer(r"([A-Z][\w'’.-]+(?: [A-Z][\w'’.-]+)?, [A-Z][\w'’.]+)[^(),]*\(", text):
        found.add(m.group(1))
    return found


@pytest.mark.parametrize("name", [n for _, files in GROUPS.values() for n in files])
def test_no_name_leaves_the_parser(name: str) -> None:
    body = raw(name)
    names = _names_in(body)
    assert len(names) >= 1
    wl = parse_witness_list(body)
    seen = repr(wl) + repr([tally(h) for h in wl.hearings])
    leaked = {n for n in names if n in seen}
    # A name is never in the output. (An organization whose name has the same shape, such as
    # 'Houston, Mayor's Office', would be the only exception; the recorded lists have none.)
    assert leaked == set(), f"{len(leaked)} names reached the parser output"
    # Nor inside an organization string, as 'Last, First' or as 'First Last'.
    orgs = [o.lower() for h in wl.hearings for e in h.entries for o in e.orgs]
    pairs = set()
    for n in names:
        last, first = (p.strip().lower() for p in n.split(",", 1))
        pairs |= {f"{last}, {first}", f"{first} {last}"}
    inside = {p for p in pairs for o in orgs if re.search(rf"(?<!\w){re.escape(p)}(?!\w)", o)}
    assert inside == set(), f"{len(inside)} names inside organization strings"


def _office_holders(body: bytes) -> list[tuple[str, list[str]]]:
    """Each organization group on the page that joins an office to its holder with a dash, as
    (the office side, the holder's words). Found by shape, so no name is spelled here."""
    text = " ".join(paragraphs(body))
    found = []
    for group in re.findall(r"\(([^()]*Attorney[^()]*)\)", text):
        sides = [s.strip() for s in re.split(r"\s+-\s+", group)]
        if len(sides) != 2:
            continue
        office = [s for s in sides if "Attorney" in s]
        holder = [s for s in sides if "Attorney" not in s]
        if len(office) == 1 and len(holder) == 1:
            found.append((office[0], holder[0].split()))
    return found


@pytest.mark.parametrize(
    ("name", "office"),
    [
        ("HB00075S.HTM", "Tarrant County Criminal District Attorney's Office"),
        ("SB03016S.HTM", "Dallas County Criminal District Attorney's Office"),
    ],
)
def test_an_office_keeps_its_name_without_its_holder(name: str, office: str) -> None:
    body = raw(name)
    (found,) = _office_holders(body)
    holder = found[1]
    assert len(holder) >= 2
    orgs = {o for h in parse_witness_list(body).hearings for e in h.entries for o in e.orgs}
    assert office in orgs
    for org in orgs:
        words = set(re.findall(r"[\w’']+", org))
        assert not words & set(holder), "part of an office holder's name reached an org string"


HARRIS = "Harris County District"
HARRIS_CDA = "Harris County Criminal District Attorney's Office"


@pytest.mark.parametrize(
    ("group", "orgs"),
    [
        # An office and its holder: the office stays, the name goes.
        ("Harris County District Attorney Jane Placeholder", (f"{HARRIS} Attorney's Office",)),
        ("Jane Placeholder - Harris County Criminal District Attorney", (HARRIS_CDA,)),
        ("Harris County Criminal District Attorney – Jane Placeholder", (HARRIS_CDA,)),
        ("Jane Placeholder, Travis County Attorney", ("Travis County Attorney's Office",)),
        ("Jane Q. Placeholder Jr., Bexar County Sheriff", ("Bexar County Sheriff's Office",)),
        (
            "Office of Harris County Commissioner Jane Placeholder",
            ("Harris County Commissioner's Office",),
        ),
        ("Attorney General Jane Placeholder", ("Attorney General's Office",)),
        ("Jane Placeholder - Texas AFT", ("Texas AFT",)),
        # A name with no office that has a jurisdiction: an individual, the string dropped.
        ("Office of Jane Placeholder", ()),
        ("Jane Placeholder's Office", ()),
        ("Sheriff Jane Placeholder", ()),
        ("State Senator Jane Placeholder", ()),
        ("Jane Placeholder", ()),
        ("Placeholder, Jane", ()),
        ("Commissioner Jane Placeholder Precinct 2", ()),
        ("Self; Jane Placeholder", ()),
        # Organizations stay as printed, firms named after people included.
        ("Texas Oil and Gas Association", ("Texas Oil and Gas Association",)),
        ("City of Garland, Texas", ("City of Garland, Texas",)),
        ("Schwartz, Page & Harding, LLP", ("Schwartz, Page & Harding, LLP",)),
        ("Placeholder & Sample, P.C.", ("Placeholder & Sample, P.C.",)),
        ("Placeholder Sample PLLC", ("Placeholder Sample PLLC",)),
        ("Office of the Attorney General", ("Office of the Attorney General",)),
        ("Comptroller of Public Accounts", ("Comptroller of Public Accounts",)),
        ("Harris County District Attorney's Office", ("Harris County District Attorney's Office",)),
        ("Harris County Commissioners Court", ("Harris County Commissioners Court",)),
        ("In Child’s Best Interest", ("In Child’s Best Interest",)),
        ("Self; Texas AFT", ("Texas AFT",)),
    ],
)  # fmt: skip
def test_a_person_s_name_never_stays_in_an_organization(group: str, orgs: tuple[str, ...]) -> None:
    assert entry_orgs([group]) == orgs


def test_an_organization_that_repeats_the_witness_s_name_is_an_individual() -> None:
    witness = ("Placeholder", "Jane")
    assert entry_orgs(["Jane Placeholder Consulting"], witness) == ()
    assert entry_orgs(["Placeholder Family Trust"], witness) == ("Placeholder Family Trust",)
    assert entry_orgs(["Placeholder Jane PLLC"], witness) == ("Placeholder Jane PLLC",)


def test_an_unseparable_entry_counts_as_an_individual() -> None:
    page = (
        b"<p>WITNESS LIST</p><p>HB 9</p><p>HOUSE COMMITTEE REPORT</p>"
        b"<p>Ways &amp; Means Committee</p><p>March 3, 2025 - 10:00 AM</p><p>For :</p>"
        b"<p>Sample, Pat (Office of Jane Placeholder)</p>"
        b"<p>Example, Lee (Harris County District Attorney Jane Placeholder)</p>"
    )
    (h,) = parse_witness_list(page).hearings
    t = tally(h)
    assert [o.name for o in t.orgs] == ["Harris County District Attorney's Office"]
    assert t.individuals == (("pro", "testify", 1),)
    assert "Placeholder" not in repr(parse_witness_list(page)) + repr(t)


def test_recorded_listings_read_as_folders_and_files() -> None:
    kinds = entries(raw("l-html.txt").decode().splitlines())
    assert [k.name for k in kinds if k.folder][:2] == [
        "house_bills",
        "house_concurrent_resolutions",
    ]
    files = entries(raw("l-hb00.txt").decode().splitlines())
    assert all(not f.folder for f in files) and len(files) == 70
    assert sum(file_name(f.name) is not None for f in files) == 70


# --- the runner against a scratch database ----------------------------------------------------


class ListingFtp(FakeFtp):
    """The kit's FTP server with LIST: each folder's entries in the TLC's MS-DOS style. A file's
    line is its recorded one (time and size), with the size of the body it serves; a folder's
    time follows its contents, as the TLC's do."""

    def __init__(self, files: dict[str, tuple[bytes, str]], stamps: dict[str, str]) -> None:
        super().__init__(files)
        self.stamps = stamps  # file path -> 'MM-DD-YY  HH:MMAM'

    def _line(self, path: str, name: str) -> str:
        full = f"{path.rstrip('/')}/{name}"
        if full in self.files:
            return f"{self.stamps[full]} {len(self.files[full][0]):>20} {name}"
        digest = hashlib.sha256(
            b"".join(
                k.encode() + v[0] + self.stamps[k].encode()
                for k, v in sorted(self.files.items())
                if k.startswith(full + "/")
            )
        ).digest()
        when = f"01-{digest[0] % 28 + 1:02d}-25  {digest[1] % 12 + 1:02d}:00AM"
        return f"{when}       <DIR>          {name}"

    def retrlines(self, cmd: str, callback: Callable[[str], Any]) -> str:
        self.commands.append(cmd)
        path = cmd.partition(" ")[2]
        prefix = path.rstrip("/") + "/"
        names = sorted({p[len(prefix) :].split("/")[0] for p in self.files if p.startswith(prefix)})
        if not names:
            raise ftplib.error_perm("550 The system cannot find the path specified.")
        for name in names:
            callback(self._line(path, name))
        return "226 Transfer complete."


def recorded() -> tuple[dict[str, tuple[bytes, str]], dict[str, str]]:
    files: dict[str, tuple[bytes, str]] = {}
    stamps: dict[str, str] = {}
    for group, (listing, names) in GROUPS.items():
        lines = {
            e.split()[-1]: " ".join(e.split()[:2])
            for e in raw(listing).decode().splitlines()
            if e.strip()
        }
        for name in names:
            path = f"{ROOT}/{group}/{name}"
            files[path] = (raw(name), "20250601000000")
            stamps[path] = lines[name].replace(" ", "  ", 1)
    return files, stamps


def client(fake: FakeFtp) -> FtpClient:
    return FtpClient(UA, 0, connect=fake.connect)


def seed(db: Any, bills: list[str] = BILLS) -> str:
    ensure_state(db, "tx")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '89R', '89th Legislature (2025)', 'regular', true,"
        " '2025-01-14', '2025-06-02') returning id::text",
        (TX,),
    )
    session_id = str(cur.fetchone()[0])
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, kind, source_key)"
        " values (%s, 'tx-lower', 'Ways & Means', 'fiscal', 'test/tx-lower/ways-means')",
        (TX,),
    )
    db.commit()
    for bill in bills:
        add_bill(db, session_id, bill)
    return session_id


def add_bill(db: Any, session_id: str, bill: str) -> None:
    bill_type, number = bill.split()
    cur = db.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, %s, %s, %s, %s, 'A bill', 'introduced', %s, now())",
        (TX, session_id, "tx-lower" if bill[0] == "H" else "tx-upper", bill_type, int(number),
         bill, bill.encode()),
    )  # fmt: skip
    db.commit()


def rows(db: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(sql, args)
    out = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return out


def item_record(db: Any, bill: str) -> dict[str, Any]:
    """One bill's organizations and counts across its items, by (position, mode)."""
    orgs = rows(
        db,
        "select t.position, t.mode, o.name, t.people_count from core.testimony t"
        " join core.orgs o on o.id = t.org_id join core.bills b on b.id = t.bill_id"
        " where b.identifier = %s order by 1, 2, 3",
        bill,
    )
    counts = rows(
        db,
        "select c.position, c.mode, c.individual_count from core.testimony_counts c"
        " join core.hearing_items i on i.id = c.hearing_item_id"
        " join core.bills b on b.id = i.bill_id where b.identifier = %s order by 1, 2",
        bill,
    )
    return {"orgs": orgs, "counts": {(p, m): n for p, m, n in counts}}


def table_counts(db: Any) -> dict[str, int]:
    return {
        t: count(db, f"select count(*) from core.{t}")  # noqa: S608 - fixed names
        for t in ("hearings", "hearing_items", "testimony", "testimony_counts", "bill_events")
    }


def deliveries(name: str) -> int:
    c = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    try:
        return count(
            c,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        c.close()


def test_a_first_run_writes_every_hearing_quietly(
    conn: Any,  # noqa: F811
    scratch_db: str,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    seed(conn)
    files, stamps = recorded()
    result = live.run(conn, client(ListingFtp(files, stamps)), store, now=NOW)
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == [] and deliveries(scratch_db) == 0
    assert result.counts["lists_read"] == 10
    got = table_counts(conn)
    assert got["hearings"] == 11 and got["hearing_items"] == 11 and got["bill_events"] == 0
    # HB 8's record at Ways & Means, which links the stored committee.
    hb8 = item_record(conn, "HB 8")
    assert hb8["counts"] == {("pro", "position_only"): 1}
    assert ("con", "testify", "Every Texan", 1) in hb8["orgs"]
    assert sum(r[3] for r in hb8["orgs"]) == 22
    (hearing,) = rows(
        conn,
        "select h.source_key, h.status, h.kind, c.name, h.starts_at from core.hearings h"
        " left join core.committees c on c.id = h.committee_id"
        " join core.hearing_items i on i.hearing_id = h.id join core.bills b on b.id = i.bill_id"
        " where b.identifier = 'HB 8'",
    )
    assert hearing[:4] == ("tx-witness/89R/H/ways-means/2025-03-03T10:00", "held", "committee",
                           "Ways & Means")  # fmt: skip
    assert hearing[4] == datetime(2025, 3, 3, 16, 0, tzinfo=UTC)
    # Two hearings of HB 2 in the House, one in the Senate; every list stored raw first.
    assert count(conn, "select count(*) from core.hearing_items i join core.bills b"
                 " on b.id = i.bill_id where b.identifier = 'HB 2'") == 3  # fmt: skip
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s"
                 " and url ~* '[.]htm$'", SOURCE) == 10  # fmt: skip
    state = load_cursor(conn, SOURCE, TX).value["sessions"]["89R"]
    assert state["ready"] is True and state["waiting"] == {}


def test_a_second_identical_run_writes_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    seed(conn)
    files, stamps = recorded()
    fake = ListingFtp(files, stamps)
    live.run(conn, client(fake), store, now=NOW)
    before = table_counts(conn)
    raws = count(conn, "select count(*) from ingest.raw_objects")
    snapshot = rows(conn, "select id, people_count, last_run_id from core.testimony order by 1")
    result = live.run(conn, client(fake), store, now=NOW)
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "live"
    assert result.counts["lists_read"] == 0
    assert table_counts(conn) == before
    assert count(conn, "select count(*) from ingest.raw_objects") == raws
    assert rows(conn, "select id, people_count, last_run_id from core.testimony order by 1") == (
        snapshot
    )


def test_the_same_list_read_again_writes_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    """A list whose listed time changed but whose text did not: stored raw, nothing else."""
    seed(conn)
    files, stamps = recorded()
    live.run(conn, client(ListingFtp(files, stamps)), store, now=NOW)
    snapshot = rows(conn, "select id, people_count, last_run_id from core.testimony order by 1")
    path = f"{ROOT}/house_bills/HB00001_HB00099/HB00008H.htm"
    stamps[path] = "06-01-25  09:00AM"
    result = live.run(conn, client(ListingFtp(files, stamps)), store, now=NOW)
    assert result.counts["lists_read"] == 1
    assert not any(k.startswith(("testimony_", "counts_", "hearings_", "items_"))
                   for k, v in result.counts.items() if v)  # fmt: skip
    assert rows(conn, "select id, people_count, last_run_id from core.testimony order by 1") == (
        snapshot
    )


def test_a_changed_list_replaces_the_items_record(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    seed(conn)
    files, stamps = recorded()
    live.run(conn, client(ListingFtp(files, stamps)), store, now=NOW)
    path = f"{ROOT}/house_bills/HB00001_HB00099/HB00008H.htm"
    body, mdtm = files[path]
    assert body.count(b"(Every Texan)") == 1
    files[path] = (body.replace(b"(Every Texan)", b"(Self)"), mdtm)
    stamps[path] = "06-02-25  09:00AM"
    result = live.run(conn, client(ListingFtp(files, stamps)), store, now=NOW)
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "live"
    assert run_events(conn, result.run_id) == []
    hb8 = item_record(conn, "HB 8")
    assert not any(r[2] == "Every Texan" for r in hb8["orgs"])
    assert hb8["counts"] == {("pro", "position_only"): 1, ("con", "testify"): 1}
    assert result.counts["testimony_removed"] == 1 and result.counts["counts_written"] == 1
    assert table_counts(conn)["hearing_items"] == 11


def test_two_bills_heard_at_one_meeting_share_the_hearing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    session_id = seed(conn)
    add_bill(conn, session_id, "HB 9")
    files, stamps = recorded()
    src = f"{ROOT}/house_bills/HB00001_HB00099/HB00008H.htm"
    copy = f"{ROOT}/house_bills/HB00001_HB00099/HB00009H.htm"
    files[copy] = (files[src][0].replace(b">HB 8 <", b">HB 9 <"), files[src][1])
    stamps[copy] = stamps[src]
    result = live.run(conn, client(ListingFtp(files, stamps)), store, now=NOW)
    assert result.status == "succeeded", result.errors
    shared = rows(
        conn,
        "select b.identifier, i.ordinal from core.hearing_items i"
        " join core.hearings h on h.id = i.hearing_id join core.bills b on b.id = i.bill_id"
        " where h.source_key = 'tx-witness/89R/H/ways-means/2025-03-03T10:00' order by 2",
    )
    assert shared == [("HB 8", 1), ("HB 9", 2)]


def test_a_list_waits_for_its_bill(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    session_id = seed(conn, [b for b in BILLS if b != "HR 51"])
    files, stamps = recorded()
    fake = ListingFtp(files, stamps)
    result = live.run(conn, client(fake), store, now=NOW)
    assert result.counts["waiting_for_bill"] == 1 and result.counts["lists_read"] == 9
    assert not any("HR00051H" in c for c in fake.commands if c.startswith("RETR"))
    state = load_cursor(conn, SOURCE, TX).value["sessions"]["89R"]
    assert state["ready"] is True and list(state["waiting"].values()) == ["HR 51"]
    add_bill(conn, session_id, "HR 51")
    result = live.run(conn, client(fake), store, now=NOW)
    assert result.counts["lists_read"] == 1
    assert run_kind(conn, result.run_id) == "live"
    assert item_record(conn, "HR 51")["counts"] == {
        ("pro", "position_only"): 3,
        ("con", "position_only"): 1,
    }
    assert load_cursor(conn, SOURCE, TX).value["sessions"]["89R"]["waiting"] == {}


def test_a_named_backfill_is_quiet(
    conn: Any,  # noqa: F811
    scratch_db: str,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    seed(conn)
    files, stamps = recorded()
    result = live.run(conn, client(ListingFtp(files, stamps)), store, now=NOW, backfill="89R")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert table_counts(conn)["bill_events"] == 0 and deliveries(scratch_db) == 0
    with pytest.raises(ValueError):
        live.run(conn, client(ListingFtp(files, stamps)), store, now=NOW, backfill="89")


def test_the_command_line_takes_only_a_backfill_session() -> None:
    assert live.main(["--session", "89R"]) == 2
    assert live.main(["--backfill"]) == 2


# --- the schema guard (rule 11, decision 0522) -------------------------------------------------

# The only columns the testimony tables may have. A new column fails this test, so whoever adds
# one decides, in review, that it cannot hold a person's name.
ALLOWED = {
    "hearings": {
        "id", "jurisdiction_id", "session_id", "chamber_id", "committee_id", "kind", "starts_at",
        "ends_at", "location", "status", "agenda_url", "video_url", "source_key", "content_hash",
        "removed_at", "raw_object_id", "last_run_id",
    },
    "hearing_items": {
        "id", "hearing_id", "ordinal", "bill_id", "item_kind", "description", "testimony_key",
    },
    "testimony": {
        "id", "hearing_item_id", "bill_id", "org_id", "position", "mode", "remote",
        "people_count", "source_key", "raw_object_id", "last_run_id",
    },
    "testimony_counts": {
        "hearing_item_id", "position", "mode", "individual_count", "last_run_id",
    },
    "orgs": {
        "id", "name", "normalized_name", "website", "pdc_filer_id", "merged_into", "created_at",
    },
}  # fmt: skip
PERSONISH = r"(witness|testif|signer|sign_in|person|first_name|last_name|full_name|surname)"
# Name columns that hold no testimony: legislators (core.people) and registered federal
# lobbyists, named on their public filings (decision 0324).
NAMED_ELSEWHERE = {"core.people.full_name", "core.lda_lobbyists.first_name",
                   "core.lda_lobbyists.last_name"}  # fmt: skip


def test_testimony_tables_have_exactly_their_columns(
    conn: Any,  # noqa: F811
) -> None:
    got: dict[str, set[str]] = {}
    for table, column in rows(
        conn,
        "select table_name, column_name from information_schema.columns"
        " where table_schema = 'core' and table_name = any(%s)",
        sorted(ALLOWED),
    ):
        got.setdefault(table, set()).add(column)
    assert got == ALLOWED


def test_no_column_could_hold_a_witness_name(
    conn: Any,  # noqa: F811
) -> None:
    found = {
        f"{s}.{t}.{c}"
        for s, t, c in rows(
            conn,
            "select table_schema, table_name, column_name from information_schema.columns"
            " where table_schema in ('core', 'app', 'ml', 'ingest') and column_name ~* %s",
            PERSONISH,
        )
    }
    # Columns that only point at a person row (a legislator's id) carry no name.
    pointers = {f for f in found if f.endswith(("person_id", "_person_id"))}
    assert found - pointers - NAMED_ELSEWHERE == set()
    # Nothing that records testimony may point at a person either.
    assert not {f for f in pointers if f.split(".")[1] in ALLOWED}
