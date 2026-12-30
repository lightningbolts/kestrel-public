"""Washington rules in the database (K-938, decision 0839).

Every load here goes through the real `load.LiveGetter`, which stores each payload and commits
its raw_objects row before anything is parsed (rule 3), with a fake HTTP client that answers from
the recorded files (fixtures/k938_rules): no test calls the source (rule 14). Each test runs on
its own copy of the migrated database, so the loaders' real commits and savepoints run as they
do in production.

The source is trimmed to what was recorded: the WAC root lists Title 16 only, Title 16 lists
chapter 16-104 only, the register lists 2026 and issue 26-24, and the issue lists the recorded
filings and its table of contents.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import date, time
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.rules import load, store, wa_wac, wa_wsr
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "k938_rules"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())
URL = MANIFEST
DAY = date(2026, 12, 22)
ISSUE_FILINGS = sorted(
    n.removeprefix("wsr-").removesuffix(".htm")
    for n in MANIFEST
    if re.fullmatch(r"wsr-26-24-\d{3}\.htm", n)
)


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def trim(payload: bytes, keep: Callable[[str], bool]) -> bytes:
    """A listing with only the entries whose link `keep` accepts; the head and foot stay."""
    parts = payload.decode("utf-8").split("<br>")
    dated = re.compile(r"\d{1,2}/\d{1,2}/\d{4}\s+\d")
    kept = [p for p in parts if not dated.search(p) or keep(p)]
    return "<br>".join(kept).encode("utf-8")


def source() -> dict[str, bytes]:
    """Every recorded file by URL, with the WAC and register listings trimmed to it."""
    files = {url: fixture(name) for name, url in MANIFEST.items()}
    files[URL["wac-root.html"]] = trim(fixture("wac-root.html"), lambda p: "%2016%20%20TITLE" in p)
    files[URL["wac-title-16.html"]] = trim(
        fixture("wac-title-16.html"), lambda p: "-104%20%20CHAPTER" in p or "%20%20%20TITLE" in p
    )
    files[URL["wsr-2026.html"]] = trim(fixture("wsr-2026.html"), lambda p: "/2026/24/" in p)
    recorded = set(ISSUE_FILINGS)
    files[URL["wsr-2026-24.html"]] = trim(
        fixture("wsr-2026-24.html"),
        lambda p: "26-24.htm" in p or any(f"/{n}.htm" in p for n in recorded),
    )
    return files


class FakeClient:
    """PoliteClient's `get`, answering from `files`. `fail` maps a URL to 'raise' (a network
    error), 'interrupt' (the process is stopped), or an HTTP status."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.fail: dict[str, Any] = {}
        self.requests: list[str] = []

    def get(self, url: str, *, headers: dict[str, str] | None = None) -> Response:
        self.requests.append(url)
        how = self.fail.get(url)
        if how == "raise":
            raise OSError("connection reset by peer")
        if how == "interrupt":
            raise KeyboardInterrupt
        if isinstance(how, int):
            return Response(url, how, "text/html", b"<html>Server Error</html>")
        body = self.files.get(url)
        if body is None:
            return Response(url, 404, "text/html", b"<html>Not Found</html>")
        rng = (headers or {}).get("Range")
        if rng:
            end = int(rng.rsplit("-", 1)[1])
            return Response(url, 206, "text/html", body[: end + 1])
        return Response(url, 200, "text/html", body)

    def fetched(self, name: str) -> bool:
        return URL[name] in self.requests


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_wa(c, "2025-2026")
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


TABLES = (
    "rule_codes",
    "rule_nodes",
    "rule_texts",
    "rule_statute_refs",
    "agencies",
    "rulemakings",
    "rule_filings",
    "rule_filing_sections",
    "rule_filing_statutes",
    "rule_filing_bills",
    "rule_hearings",
    "rule_events",
)


def snapshot(conn: Any) -> dict[str, list[tuple[Any, ...]]]:
    """Every rule table's rows, for the write-nothing checks."""
    return {t: sorted(rows(conn, f"select * from core.{t}"), key=repr) for t in TABLES}


def events(conn: Any) -> list[tuple[str, str]]:
    return sorted(rows(conn, "select type, subject from core.rule_events"))


def publish(day: date) -> bytes:
    """WacPublishInfo.xml with a currency date, so a test's run is not skipped as unpublished."""
    return fixture("WacPublishInfo.xml").replace(
        b"November 18, 2026", day.strftime("%B %d, %Y").replace(" 0", " ").encode()
    )


def run_wac(
    conn: Any,
    tmp: Path,
    client: FakeClient,
    kind: str | None = None,
    *,
    day: date = DAY,
    force: bool = False,
    errors: bool = False,
) -> Run:
    client.files[URL["WacPublishInfo.xml"]] = publish(day)
    kind = kind or load.wac_kind(conn, backfill=False)
    run = Run(conn, wa_wac.ADAPTER, kind, WA)
    conn.commit()
    get = load.LiveGetter(conn, DirStore(tmp), run, wa_wac.ADAPTER, client)
    load.load_wac(conn, run, get, force=force, today=day)
    run.finish()
    conn.commit()
    if not errors:
        assert run.errors == [], run.errors
    return run


def run_wsr(
    conn: Any,
    tmp: Path,
    client: FakeClient,
    kind: str = "live",
    *,
    day: date = DAY,
    force: bool = False,
    errors: bool = False,
) -> Run:
    run = Run(conn, wa_wsr.ADAPTER, kind, WA)
    conn.commit()
    get = load.LiveGetter(conn, DirStore(tmp), run, wa_wsr.ADAPTER, client)
    load.load_wsr(conn, run, get, years=[2026], force=force, today=day)
    run.finish()
    conn.commit()
    if not errors:
        assert run.errors == [], run.errors
    return run


# --- the WAC -----------------------------------------------------------------------------------


def test_wac_chapter_loads(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(source())
    run = run_wac(conn, tmp_path, client, "backfill")
    tree = {
        r[0]: r[1:]
        for r in rows(
            conn,
            "select cite, level, parent_cite, heading, status, section_count, child_count"
            " from core.rule_nodes where code = 'wac'",
        )
    }
    assert tree["WAC 16"] == ("title", None, "AGRICULTURE, DEPARTMENT OF", "current", 18, 1)
    assert tree["WAC 16-104"] == (
        "chapter",
        "WAC 16",
        "SHELL EGGS—STANDARDS, GRADES AND WEIGHT CLASSES",
        "current",
        18,
        32,
    )
    assert tree["WAC 16-104-150"] == (
        "section",
        "WAC 16-104",
        "Terms descriptive of the air cell.",
        "current",
        0,
        0,
    )
    assert len([c for c, v in tree.items() if v[3] == "repealed"]) == 14
    texts = rows(conn, "select cite, as_of from core.rule_texts where code = 'wac'")
    assert len(texts) == 18 and {r[1] for r in texts} == {DAY}
    assert rows(conn, "select section_count from core.rule_codes where code = 'wac'") == [(18,)]
    assert ("WAC 16-104-150", "RCW 69.25", "authority") in rows(
        conn, "select cite, statute_cite, kind from core.rule_statute_refs"
    )
    assert client.fetched("wac-16.htm")  # the title heading, by a ranged read
    assert events(conn) == []  # backfill silence (rule 5)
    assert run.counts["walk_complete"] == 1
    # Every payload has its raw_objects row (rule 3).
    assert rows(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id) == [
        (len(client.requests),)
    ]


def test_wac_twice_writes_nothing(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    before = snapshot(conn)
    client.requests.clear()
    run_wac(conn, tmp_path, client, day=date(2026, 12, 29))
    assert snapshot(conn) == before
    assert not [u for u in client.requests if u.endswith(".htm")]  # listings only
    run = run_wac(conn, tmp_path, client, force=True, day=date(2027, 1, 5))
    assert client.fetched("wac-16-104-150.htm")
    assert snapshot(conn) == before
    assert run.counts["texts_unchanged"] == 18


def test_wac_stops_after_one_request_when_nothing_was_published(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    client.requests.clear()
    run = Run(conn, wa_wac.ADAPTER, "live", WA)
    get = load.LiveGetter(conn, DirStore(tmp_path), run, wa_wac.ADAPTER, client)
    load.load_wac(conn, run, get, today=DAY)  # the same currency date as the full walk
    run.finish()
    conn.commit()
    assert client.requests == [URL["WacPublishInfo.xml"]]
    assert run.counts["walk_skipped"] == 1


AFTER_WAC = {
    "wac-chapter-16-104.html": "wac-chapter-16-104-after.html",
    "wac-16-104.htm": "wac-16-104-after.htm",
    "wac-16-104-150.htm": "wac-16-104-150-after.htm",
}


def after_wac(client: FakeClient) -> None:
    for name, after in AFTER_WAC.items():
        client.files[URL[name]] = fixture(after)


def test_wac_change_writes_exactly_its_events(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    assert load.wac_kind(conn, backfill=False) == "live"
    after_wac(client)
    run_wac(conn, tmp_path, client, day=date(2026, 12, 29))
    assert events(conn) == [
        ("section.changed", "WAC 16-104-150"),
        ("section.repealed", "WAC 16-104-140"),
    ]
    assert rows(
        conn,
        "select status, disposition is not null, removed_at from core.rule_nodes"
        " where cite = 'WAC 16-104-140'",
    ) == [("repealed", True, None)]
    assert rows(conn, "select section_count from core.rule_codes where code = 'wac'") == [(17,)]
    # The same change read again writes no second event.
    run_wac(conn, tmp_path, client, force=True, day=date(2026, 12, 29))
    assert len(events(conn)) == 2


def test_live_getter_survives_a_failed_fetch_and_a_server_error(conn: Any, tmp_path: Path) -> None:
    """Finding 1 and 3: a live run through LiveGetter writes each chapter in one item, and a
    chapter with a failed section keeps its old stamp, so the next run reads it again."""
    client = FakeClient(source())
    client.fail[URL["wac-16-104-150.htm"]] = "raise"
    client.fail[URL["wac-16-104-160.htm"]] = 500
    run = run_wac(conn, tmp_path, client, "backfill", errors=True)
    assert sorted(e["where"] for e in run.errors) == sorted(
        [URL["wac-16-104-150.htm"], URL["wac-16-104-160.htm"]]
    )
    texts = {r[0] for r in rows(conn, "select cite from core.rule_texts")}
    assert len(texts) == 16 and "WAC 16-104-150" not in texts
    # Neither the chapter's nor the title's stamp was stored: both are read again.
    stamps = dict(
        rows(conn, "select cite, source_stamp from core.rule_nodes where level <> 'section'")
    )
    assert stamps["WAC 16-104"] is None and stamps["WAC 16"] is None
    assert "walk_complete" not in run.counts
    assert load.wac_kind(conn, backfill=False) == "backfill"  # finding 4

    client.fail.clear()
    client.requests.clear()
    run = run_wac(conn, tmp_path, client)
    assert run.kind == "backfill"  # the first full load never finished
    assert client.fetched("wac-16-104.htm") and client.fetched("wac-16-104-150.htm")
    assert not client.fetched("wac-16-104-130.htm")  # stored with its stamp the first time
    assert len(rows(conn, "select cite from core.rule_texts")) == 18
    assert events(conn) == []
    assert load.wac_kind(conn, backfill=False) == "live"


def test_an_interrupted_run_keeps_every_chapter_it_finished(conn: Any, tmp_path: Path) -> None:
    """Finding 9: a chapter is committed when it is written, not at the end of its title."""
    files = source()
    files[URL["wac-title-16.html"]] = trim(
        fixture("wac-title-16.html"),
        lambda p: "-104%20%20CHAPTER" in p or "-750%20%20CHAPTER" in p or "%20%20%20TITLE" in p,
    )
    client = FakeClient(files)
    chapter_750 = URL["wac-title-16.html"] + "WAC%20%2016%20-750%20%20CHAPTER/"
    client.fail[chapter_750] = "interrupt"
    client.files[URL["WacPublishInfo.xml"]] = publish(DAY)
    run = Run(conn, wa_wac.ADAPTER, "backfill", WA)
    conn.commit()
    get = load.LiveGetter(conn, DirStore(tmp_path), run, wa_wac.ADAPTER, client)
    with pytest.raises(KeyboardInterrupt):
        load.load_wac(conn, run, get, today=DAY)
    conn.rollback()
    assert len(rows(conn, "select 1 from core.rule_texts")) == 18


def test_a_failed_chapter_file_removes_nothing(conn: Any, tmp_path: Path) -> None:
    """Finding 2: removals need the chapter file and the whole listing."""
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    live = "select count(*) from core.rule_nodes where level = 'section' and removed_at is null"
    before = rows(conn, live)

    # 16-104-140 is gone from the listing, but the chapter file did not arrive.
    client.files[URL["wac-chapter-16-104.html"]] = fixture("wac-chapter-16-104-after.html")
    client.fail[URL["wac-16-104.htm"]] = 500
    run_wac(conn, tmp_path, client, errors=True, day=date(2026, 12, 29))
    assert rows(conn, live) == before
    assert rows(conn, "select removed_at from core.rule_nodes where cite = 'WAC 16-104-140'") == [
        (None,)
    ]

    # A listing cut off in the middle is not a listing.
    client.fail.clear()
    listing = fixture("wac-chapter-16-104-after.html")
    client.files[URL["wac-chapter-16-104.html"]] = listing[: listing.index(b"-104%20-200.htm")]
    run = run_wac(conn, tmp_path, client, errors=True, day=date(2026, 12, 30))
    assert any("cut off" in e["message"] for e in run.errors)
    assert rows(conn, live) == before


def test_a_section_still_named_by_the_chapter_file_is_not_removed(
    conn: Any, tmp_path: Path
) -> None:
    """Finding 2: a listing that lost a line cannot remove a section the chapter file names."""
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    client.files[URL["wac-chapter-16-104.html"]] = trim(
        fixture("wac-chapter-16-104.html"), lambda p: "-130.htm" not in p
    )
    run = run_wac(conn, tmp_path, client, force=True, day=date(2026, 12, 29))
    assert run.counts["removals_kept_named"] == 1
    assert run.counts["nodes_removed"] == 0
    assert rows(
        conn,
        "select status, removed_at from core.rule_nodes where cite = 'WAC 16-104-130'",
    ) == [("current", None)]


def test_a_mass_removal_is_refused(conn: Any, tmp_path: Path) -> None:
    """Finding 2: a chapter whose listing and chapter file both lose most sections at once
    changes nothing and logs an error."""
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    keep = ("-130.htm", "-150.htm")
    client.files[URL["wac-chapter-16-104.html"]] = trim(
        fixture("wac-chapter-16-104.html"),
        lambda p: "CHAPTER.htm" in p or any(k in p for k in keep),
    ).replace(b"11/27/2024 12:00 PM        17693", b"12/23/2026  7:30 AM        17000")
    chapter = fixture("wac-16-104.htm").decode("utf-8-sig")
    for s in range(160, 380, 10):
        chapter = re.sub(
            rf'<tr><td style="white-space:nowrap[^>]*>(?:(?!</tr>).)*16-104-{s}</td>.*?</tr>',
            "",
            chapter,
            flags=re.S,
        )
    chapter = re.sub(
        r'<tr><td style="white-space:nowrap[^>]*>(?:(?!</tr>).)*16-104-140</td>.*?</tr>',
        "",
        chapter,
        flags=re.S,
    )
    client.files[URL["wac-16-104.htm"]] = chapter.encode()
    run = run_wac(conn, tmp_path, client, errors=True, day=date(2026, 12, 29))
    assert any("refused" in e["message"] for e in run.errors)
    assert rows(
        conn, "select count(*) from core.rule_nodes where level = 'section' and removed_at is null"
    ) == [(32,)]


def test_a_stamp_alone_does_not_move_changed_at(conn: Any, tmp_path: Path) -> None:
    """Finding 6."""
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    sql = "select changed_at, source_stamp from core.rule_nodes where cite = 'WAC 16-104-150'"
    (before,) = rows(conn, sql)
    client.files[URL["wac-chapter-16-104.html"]] = fixture("wac-chapter-16-104.html").replace(
        b" 2/20/2023  4:45 PM         1297", b"12/23/2026  7:30 AM         1297"
    )
    run_wac(conn, tmp_path, client, day=date(2026, 12, 29))
    (after,) = rows(conn, sql)
    assert after[1] != before[1]  # the new stamp is stored
    assert after[0] == before[0]  # the text did not change
    assert events(conn) == []


def test_every_change_of_a_section_is_an_event(conn: Any, tmp_path: Path) -> None:
    """Finding 7: A, B, C, then B again is three changes."""
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    url = URL["wac-16-104-150.htm"]
    a = fixture("wac-16-104-150.htm")
    b = fixture("wac-16-104-150-after.htm")
    c = b.replace(b"in inches", b"in millimeters")
    listing = fixture("wac-chapter-16-104.html")
    for i, body in enumerate((b, c, b)):
        day = date(2026, 12, 23 + i)
        client.files[url] = body
        client.files[URL["wac-chapter-16-104.html"]] = listing.replace(
            b" 2/20/2023  4:45 PM         1297", f"12/{23 + i}/2026  7:30 AM  {1300 + i}".encode()
        )
        run_wac(conn, tmp_path, client, day=day)
    assert a != b
    assert events(conn) == [("section.changed", "WAC 16-104-150")] * 3


# --- the register ------------------------------------------------------------------------------


def seed_links(conn: Any) -> dict[str, Any]:
    """The bills and one statute the filings' links resolve against."""
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (WA,),
    )
    session = cur.fetchone()[0]
    cur.execute(
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('test', %s, 'backfill', 'succeeded', 't') returning id",
        (WA,),
    )
    run_id = cur.fetchone()[0]
    ids = {}
    for ident, law in (
        ("HB 2088", "Chapter 18, Laws of 2026"),  # its own session law
        ("SB 5998", None),  # no session law stored: matched by number and session
        ("HB 2339", None),
        ("SB 5999", None),  # its final action says chapter 139: 052's SHB 2339 conflicts
        ("HB 1111", None),  # its final action says chapter 261
    ):
        bill_type, number = ident.split()
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, session_law_cite, content_hash, changed_at, last_run_id)"
            " values (%s, %s, %s, %s, %s, 'An act', 'enacted', %s, %s, now(), %s) returning id",
            (WA, session, bill_type, int(number), ident, law, ident.encode(), run_id),
        )
        ids[ident] = cur.fetchone()[0]
    for ident, words in (
        ("SB 5999", "Chapter 139, 2026 Laws."),
        ("HB 1111", "Chapter 261, 2026 Laws."),
    ):
        cur.execute(
            "insert into core.bill_actions (bill_id, ordinal, acted_on, actor, description,"
            " action_hash) values (%s, 9, '2026-03-20', 'executive', %s, %s)",
            (ids[ident], words, words.encode()),
        )
    cur.execute(
        "insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key,"
        " source_url, official_url, depth) values (%s, 'RCW 17.24.011', 'section', 'RCW 17.24',"
        " '0017.24.011', 'x', 'y', 2) returning id",
        (WA,),
    )
    ids["RCW 17.24.011"] = cur.fetchone()[0]
    conn.commit()
    return ids


def without(client: FakeClient, number: str) -> None:
    """The issue listing without one filing, as if it had not been filed yet."""
    url = URL["wsr-2026-24.html"]
    client.files[url] = trim(client.files[url], lambda p: f"/{number}.htm" not in p)


def test_register_issue_loads(conn: Any, tmp_path: Path) -> None:
    ids = seed_links(conn)
    client = FakeClient(source())
    run = run_wsr(conn, tmp_path, client, "backfill")
    assert events(conn) == []  # backfill silence (rule 5)
    assert run.counts["filings_added"] == len(ISSUE_FILINGS) == 14
    f = {
        r[0]: r[1:]
        for r in rows(
            conn,
            "select f.document_number, f.kind, a.name, f.filed_on, f.published_on,"
            " f.comments_close_on, f.effective_on, r.key, f.source_stamp is not null"
            " from core.rule_filings f left join core.agencies a on a.id = f.agency_id"
            " left join core.rulemakings r on r.id = f.rulemaking_id",
        )
    }
    published = date(2026, 12, 16)  # the issue's official publication date (finding 7)
    assert f["26-24-057"] == (
        "proposed",
        "Agriculture, Department of",
        date(2026, 11, 24),
        published,
        date(2027, 1, 6),
        None,
        "26-13-106",
        True,
    )
    assert f["26-24-033"][:7] == (
        "final",
        "Agriculture, Department of",
        date(2026, 11, 23),
        published,
        None,
        date(2026, 12, 24),
        "26-20-084",
    )
    assert f["26-24-064"][1] == "Board of Osteopathic Medicine and Surgery"
    assert f["26-24-052"][1] == "Board of Nursing"
    assert f["26-24-058"][6] == "25-05-039"
    assert f["26-24-065"][6] == "26-24-065"  # a preproposal starts its own rulemaking
    assert f["26-24-005"][0] == "notice" and f["26-24-005"][6] is None
    assert f["26-24-117"][6] is None and f["26-24-059"][6] is None
    assert rows(
        conn,
        "select p.name from core.agencies a join core.agencies p on p.id = a.parent_id"
        " where a.name = 'Board of Osteopathic Medicine and Surgery'",
    ) == [("Health, Department of",)]
    assert rows(
        conn, "select code_titles from core.agencies where name = 'Agriculture, Department of'"
    ) == [(["16", "24", "60", "142", "224"],)]
    # The hearing and the comment deadline fall on one day; the hearing is named.
    assert rows(
        conn,
        "select stage, next_kind, next_on, title, filing_count from core.rulemakings"
        " where key = '26-13-106'",
    ) == [
        ("proposed", "hearing", date(2027, 1, 6), "Chapter 16-483 WAC, Grape pest quarantine.", 1)
    ]
    assert rows(
        conn,
        "select h.held_on, h.starts_at, h.place from core.rule_hearings h"
        " join core.rule_filings f on f.id = h.filing_id where f.document_number = '26-24-057'",
    ) == [(date(2027, 1, 6), time(10, 0), "via Microsoft Teams conference call")]
    assert rows(
        conn,
        "select s.cite, s.kind, s.statute_node_id from core.rule_filing_statutes s"
        " join core.rule_filings f on f.id = s.filing_id"
        " where f.document_number = '26-24-057' order by s.cite",
    ) == [
        ("RCW 17.24", "implements", None),  # not stored: no link
        ("RCW 17.24.011", "authority", ids["RCW 17.24.011"]),
        ("RCW 17.24.041", "authority", None),
    ]
    assert rows(
        conn,
        "select f.document_number, b.bill_id, b.how, b.cited from core.rule_filing_bills b"
        " join core.rule_filings f on f.id = b.filing_id order by 1",
    ) == [
        (
            "26-24-041",
            ids["SB 5998"],
            "number_and_session",
            "chapter 268, Laws of 2026 (ESSB 5998)",
        ),
        ("26-24-049", ids["HB 2088"], "session_law", "SHB 2088 (chapter 18, Laws of 2026)"),
        ("26-24-092", ids["HB 1111"], "session_law", "chapter 261, Laws of 2026"),
    ]  # 26-24-052's SHB 2339 names chapter 139, which is SB 5999's: no certain match, no link
    assert run.counts["bills_conflict"] == 1
    assert rows(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id) == [
        (len(client.requests),)
    ]


def test_register_twice_writes_nothing(conn: Any, tmp_path: Path) -> None:
    seed_links(conn)
    client = FakeClient(source())
    run_wsr(conn, tmp_path, client, "backfill")
    before = snapshot(conn)
    client.requests.clear()
    run_wsr(conn, tmp_path, client)
    assert snapshot(conn) == before
    assert not [u for u in client.requests if re.search(r"/\d\d-\d\d-\d{3}\.htm$", u)]
    run = run_wsr(conn, tmp_path, client, force=True)
    assert client.fetched("wsr-26-24-057.htm")
    assert snapshot(conn) == before
    assert run.counts["filings_unchanged"] == len(ISSUE_FILINGS)


def after_057(client: FakeClient, body: bytes, stamp: str) -> None:
    client.files[URL["wsr-26-24-057.htm"]] = body
    listing = client.files[URL["wsr-2026-24.html"]]
    client.files[URL["wsr-2026-24.html"]] = re.sub(
        rb"\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2} [AP]M\s+15340 "
        rb"(?=<A HREF=\"/law/wsr/2026/24/26-24-057)",
        stamp.encode() + b"        15340 ",
        listing,
    )


def test_register_change_writes_exactly_its_events(conn: Any, tmp_path: Path) -> None:
    seed_links(conn)
    client = FakeClient(source())
    full = client.files[URL["wsr-2026-24.html"]]
    without(client, "26-24-065")
    run_wsr(conn, tmp_path, client, "backfill")
    assert events(conn) == []
    client.files[URL["wsr-2026-24.html"]] = full
    after_057(client, fixture("wsr-26-24-057-after.htm"), "12/23/2026  8:00 AM")
    run_wsr(conn, tmp_path, client)
    assert events(conn) == [
        ("filing.changed", "26-24-057"),
        ("filing.published", "26-24-065"),
        ("hearing.scheduled", "26-24-057"),
    ]
    assert rows(
        conn,
        "select occurred_on, payload->>'held_on' from core.rule_events"
        " where type = 'hearing.scheduled'",
    ) == [(date(2027, 1, 8), "2027-01-08")]
    assert rows(conn, "select next_on from core.rulemakings where key = '26-13-106'") == [
        (date(2027, 1, 6),)
    ]
    run_wsr(conn, tmp_path, client, force=True)
    assert len(events(conn)) == 3


def test_every_change_of_a_filing_is_an_event(conn: Any, tmp_path: Path) -> None:
    """Finding 7: A, B, C, then B again is three filing.changed events."""
    client = FakeClient(source())
    run_wsr(conn, tmp_path, client, "backfill")
    b = fixture("wsr-26-24-057-after.htm")
    c = b.replace(b"Grape pest quarantine.", b"Grape pest quarantine rules.")
    for i, body in enumerate((b, c, b)):
        after_057(client, body, f"12/{23 + i}/2026  8:00 AM")
        run_wsr(conn, tmp_path, client, day=date(2026, 12, 23 + i))
    changed = [e for e in events(conn) if e[0] == "filing.changed"]
    assert changed == [("filing.changed", "26-24-057")] * 3


def test_an_unfinished_year_stays_silent(conn: Any, tmp_path: Path) -> None:
    """Finding 4: a year whose first load did not finish writes no events until it does."""
    client = FakeClient(source())
    client.fail[URL["wsr-2026-24.html"]] = 500
    run_wsr(conn, tmp_path, client, "backfill", errors=True)
    client.fail.clear()
    without(client, "26-24-065")
    run_wsr(conn, tmp_path, client)  # a live run, but 2026 was never fully read
    assert events(conn) == []
    client.files = source()
    run_wsr(conn, tmp_path, client)
    assert events(conn) == [("filing.published", "26-24-065")]


def test_register_live_getter_survives_a_failed_fetch(conn: Any, tmp_path: Path) -> None:
    """Finding 1: a network error inside LiveGetter is logged and the rest of the issue is
    written; the filing is read again next run."""
    client = FakeClient(source())
    client.fail[URL["wsr-26-24-057.htm"]] = "raise"
    run = run_wsr(conn, tmp_path, client, "backfill", errors=True)
    assert [e["where"] for e in run.errors] == [URL["wsr-26-24-057.htm"]]
    assert rows(conn, "select count(*) from core.rule_filings") == [(13,)]
    assert (
        rows(
            conn,
            "select 1 from core.rule_filings where document_number = '26-24-057'",
        )
        == []
    )
    client.fail.clear()
    run_wsr(conn, tmp_path, client, "backfill")
    assert rows(conn, "select count(*) from core.rule_filings") == [(14,)]
    assert events(conn) == []


def test_a_filing_without_its_contents_row_is_read_again(conn: Any, tmp_path: Path) -> None:
    """Finding 5: with the table of contents missing, the filing is stored without its stamp,
    and the next run repairs its agency and publication date."""
    client = FakeClient(source())
    client.fail[URL["wsr-26-24.htm"]] = 500
    run_wsr(conn, tmp_path, client, "backfill", errors=True)
    sql = (
        "select a.name, f.published_on, f.source_stamp from core.rule_filings f"
        " left join core.agencies a on a.id = f.agency_id where f.document_number = '26-24-064'"
    )
    ((agency, published, stamp),) = rows(conn, sql)
    assert (published, stamp) == (None, None)
    client.fail.clear()
    run_wsr(conn, tmp_path, client, "backfill")
    ((agency, published, stamp),) = rows(conn, sql)
    assert (agency, published) == (
        "Board of Osteopathic Medicine and Surgery",
        date(2026, 12, 16),
    )
    assert stamp is not None


def test_a_filing_stored_before_its_contents_file_is_read_again(conn: Any, tmp_path: Path) -> None:
    """Finding 1: no contents row means no stamp, so the filing is repaired when it arrives."""
    client = FakeClient(source())
    original = client.files[URL["wsr-2026-24.html"]]
    client.files[URL["wsr-2026-24.html"]] = trim(
        original, lambda p: "/law/wsr/2026/24/26-24.htm" not in p
    )
    run_wsr(conn, tmp_path, client, "backfill")
    sql = (
        "select a.name, f.published_on, f.source_stamp from core.rule_filings f"
        " left join core.agencies a on a.id = f.agency_id where f.document_number = '26-24-064'"
    )
    ((agency, published, stamp),) = rows(conn, sql)
    assert stamp is None and published is None
    client.files[URL["wsr-2026-24.html"]] = original
    client.requests.clear()
    run_wsr(conn, tmp_path, client, "live")
    assert client.fetched("wsr-26-24-064.htm")
    ((agency, published, stamp),) = rows(conn, sql)
    assert (agency, published) == (
        "Board of Osteopathic Medicine and Surgery",
        date(2026, 12, 16),
    )
    assert stamp is not None
    assert events(conn) == []  # repairing the contents metadata is not a change


def test_a_failed_contents_fetch_keeps_known_metadata(conn: Any, tmp_path: Path) -> None:
    """Finding 2: an HTTP 500 on the contents file changes nothing already stored."""
    client = FakeClient(source())
    run_wsr(conn, tmp_path, client, "backfill")
    before = snapshot(conn)
    sql = (
        "select published_on, agency_id, source_stamp from core.rule_filings"
        " where document_number = '26-24-057'"
    )
    kept = rows(conn, sql)
    after_057(client, fixture("wsr-26-24-057.htm"), "12/23/2026  8:00 AM")
    client.fail[URL["wsr-26-24.htm"]] = 500
    run = run_wsr(conn, tmp_path, client, "live", day=date(2026, 12, 29), errors=True)
    assert [e["where"] for e in run.errors] == [URL["wsr-26-24.htm"]]
    assert rows(conn, sql) == kept
    assert events(conn) == []
    assert snapshot(conn) == before


def test_a_filing_without_contents_keeps_its_stamp_after_60_days(conn: Any, tmp_path: Path) -> None:
    """Findings 1 and 2: missing contents are retried for 60 days, then not fetched for ever."""
    client = FakeClient(source())
    original = client.files[URL["wsr-2026-24.html"]]
    client.files[URL["wsr-2026-24.html"]] = trim(
        original, lambda p: "/law/wsr/2026/24/26-24.htm" not in p
    )
    run_wsr(conn, tmp_path, client, "backfill")
    sql = "select source_stamp from core.rule_filings where document_number = '26-24-064'"
    assert rows(conn, sql) == [(None,)]
    run_wsr(conn, tmp_path, client, "backfill", day=date(2027, 2, 20))
    assert rows(conn, sql) != [(None,)]
    client.requests.clear()
    run_wsr(conn, tmp_path, client, "backfill", day=date(2027, 2, 21))
    assert not client.fetched("wsr-26-24-064.htm")


def test_a_repair_does_not_hide_a_real_amendment(conn: Any, tmp_path: Path) -> None:
    """Finding 3: a filing without a stamp that receives a hearing emits both events."""
    client = FakeClient(source())
    run_wsr(conn, tmp_path, client, "backfill")
    conn.cursor().execute("update core.rule_filings set source_stamp = null")
    conn.commit()
    after_057(client, fixture("wsr-26-24-057-after.htm"), "12/23/2026  8:00 AM")
    run_wsr(conn, tmp_path, client, "live", day=date(2026, 12, 29))
    assert events(conn) == [
        ("filing.changed", "26-24-057"),
        ("hearing.scheduled", "26-24-057"),
    ]


def test_republished_contents_do_not_move_published_on(conn: Any, tmp_path: Path) -> None:
    """Finding 7: a reposted contents file stamp never changes the official date."""
    client = FakeClient(source())
    run_wsr(conn, tmp_path, client, "backfill")
    before = snapshot(conn)
    listing = client.files[URL["wsr-2026-24.html"]]
    client.files[URL["wsr-2026-24.html"]] = listing.replace(
        b"12/14/2026  9:05 AM        89841", b"12/18/2026  9:05 AM        89841"
    )
    assert client.files[URL["wsr-2026-24.html"]] != listing
    run_wsr(conn, tmp_path, client, "live", force=True, day=date(2026, 12, 29))
    assert rows(conn, "select distinct published_on from core.rule_filings") == [
        (date(2026, 12, 16),)
    ]
    assert events(conn) == []
    assert snapshot(conn) == before


def test_a_restored_repealed_section_is_fetched_again(conn: Any, tmp_path: Path) -> None:
    """Finding 4: a section whose stored status is repealed is always fetched when listed."""
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    after_wac(client)
    run_wac(conn, tmp_path, client, day=date(2026, 12, 29))
    assert rows(
        conn,
        "select status from core.rule_nodes where cite = 'WAC 16-104-140'",
    ) == [("repealed",)]
    for name in AFTER_WAC:
        client.files[URL[name]] = fixture(name)
    client.requests.clear()
    run_wac(conn, tmp_path, client, day=date(2026, 12, 30))
    assert client.fetched("wac-16-104-140.htm")
    assert rows(
        conn,
        "select status from core.rule_nodes where cite = 'WAC 16-104-140'",
    ) == [("current",)]


def test_an_undated_newer_filing_sets_the_stage(conn: Any) -> None:
    """Finding 8: register-number order decides when a date is missing, and stage_on is null."""
    run = Run(conn, wa_wsr.ADAPTER, "backfill", WA)
    conn.commit()

    def add(number: str, kind: str, filed: date | None, priors: list[str]) -> Any:
        values: dict[str, Any] = {c: None for c in store.FILING_COLUMNS}
        values.update(
            kind=kind,
            source_kind=kind.upper(),
            filed_on=filed,
            prior_numbers=priors,
            source_url=f"u{number}",
            source_key=f"t:{number}",
            content_hash=number.encode(),
            last_run_id=run.id,
        )
        fid, _ = store.upsert_filing(conn, WA, number, values)
        return store.group(conn, WA, fid, number, priors, run.id)

    first = add("26-03-001", "proposed", date(2026, 2, 2), [])
    add("26-09-001", "final", None, ["26-03-001"])
    assert rows(
        conn,
        "select stage, stage_on, first_filed_on, filing_count from core.rulemakings where id = %s",
        first,
    ) == [("final", None, date(2026, 2, 2), 2)]


def test_withdrawal_joins_and_merges_rulemakings(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(source())
    run = Run(conn, wa_wsr.ADAPTER, "backfill", WA)
    conn.commit()
    get = load.LiveGetter(conn, DirStore(tmp_path), run, wa_wsr.ADAPTER, client)
    agencies = store.Agencies(conn, WA, run.id)
    raw = get(URL["wsr-26-17-073.htm"])
    assert raw is not None
    load.process_filing(
        conn,
        run,
        raw,
        "26-17-073",
        issue="26-17",
        toc=None,
        published_on=None,
        stamp="s",
        url=URL["wsr-26-17-073.htm"],
        agencies=agencies,
        today=DAY,
    )
    assert rows(conn, "select key, stage, filing_count from core.rulemakings") == [
        ("26-03-002", "withdrawn", 1)
    ]

    def add(number: str, kind: str, filed: date | None, priors: list[str]) -> Any:
        values: dict[str, Any] = {c: None for c in store.FILING_COLUMNS}
        values.update(
            kind=kind,
            source_kind=kind.upper(),
            filed_on=filed,
            prior_numbers=priors,
            source_url=f"u{number}",
            source_key=f"t:{number}",
            content_hash=number.encode(),
            last_run_id=run.id,
        )
        fid, _ = store.upsert_filing(conn, WA, number, values)
        return store.group(conn, WA, fid, number, priors, run.id)

    a = add("26-01-001", "preproposal", date(2026, 1, 2), [])
    b = add("26-05-001", "final", date(2026, 3, 2), ["26-03-001"])
    assert a != b
    c = add("26-03-001", "proposed", date(2026, 2, 2), ["26-01-001"])
    assert c == a
    got = rows(conn, "select key, stage, filing_count from core.rulemakings order by key")
    assert ("26-01-001", "final", 3) in got and len(got) == 2

    # Finding 11: no date is made up for a filing with none, and a later day changes nothing.
    d = add("26-09-001", "preproposal", None, [])
    sql = "select stage_on, first_filed_on, changed_at from core.rulemakings where id = %s"
    (first,) = rows(conn, sql, d)
    assert first[:2] == (None, None)
    assert store.refresh_rulemaking(conn, d, run.id) is False
    assert rows(conn, sql, d) == [first]


def test_a_forced_read_links_a_bill_stored_since(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(source())
    run_wsr(conn, tmp_path, client, "backfill")
    assert rows(conn, "select 1 from core.rule_filing_bills") == []
    ids = seed_links(conn)
    run_wsr(conn, tmp_path, client, force=True)
    assert rows(
        conn,
        "select f.document_number, b.bill_id, b.how from core.rule_filing_bills b"
        " join core.rule_filings f on f.id = b.filing_id where f.document_number = '26-24-049'",
    ) == [("26-24-049", ids["HB 2088"], "session_law")]
    assert events(conn) == []  # no filing changed


# --- review fixes -----------------------------------------------------------------------------


def _changed_chapter_file_listing(client: FakeClient, stamp: bytes) -> None:
    listing = client.files[URL["wac-chapter-16-104.html"]]
    client.files[URL["wac-chapter-16-104.html"]] = listing.replace(
        b"11/27/2024 12:00 PM        17693", stamp
    )


def test_a_wac_error_page_cannot_erase_a_chapter(conn: Any, tmp_path: Path) -> None:
    """Finding 1: a successful response with an error page, a wrong chapter identity, or no
    sections keeps the stored chapter, its sections, and its stamp."""
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    live = (
        "select count(*) from core.rule_nodes where code = 'wac' and level = 'section'"
        " and removed_at is null"
    )
    stamp_sql = "select source_stamp from core.rule_nodes where cite = 'WAC 16-104'"
    stamp = rows(conn, stamp_sql)
    assert rows(conn, live) == [(32,)]

    _changed_chapter_file_listing(client, b"12/23/2026   7:30 AM        17000")
    client.files[URL["wac-16-104.htm"]] = (
        b"<html><body><!-- field: Citations -->Chapter 16-104 WAC<!-- field: -->"
        b"<div><!-- field: CaptionsTitles -->SHELL EGGS<!-- field: --></div></body></html>"
    )
    run = run_wac(conn, tmp_path, client, day=date(2026, 12, 29), errors=True)
    assert run.errors
    assert rows(conn, live) == [(32,)]
    assert rows(conn, stamp_sql) == stamp
    assert events(conn) == []

    client.files[URL["wac-16-104.htm"]] = fixture("wac-16-104.htm").replace(
        b"Chapter 16-104 WAC", b"Chapter 16-105 WAC"
    )
    run = run_wac(conn, tmp_path, client, day=date(2026, 12, 30), errors=True)
    assert run.errors
    assert rows(conn, live) == [(32,)]
    assert rows(conn, stamp_sql) == stamp
    assert events(conn) == []


def test_a_wac_error_page_cannot_erase_a_title_heading(conn: Any, tmp_path: Path) -> None:
    """Finding 1: a failed title heading response keeps the stored heading and stamp."""
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    sql = "select heading, source_stamp from core.rule_nodes where cite = 'WAC 16'"
    before = rows(conn, sql)
    listing = client.files[URL["wac-title-16-head.html"]].replace(
        b" 12/9/2026  8:10 AM      1218503", b"12/23/2026  7:30 AM      1218000"
    )
    client.files[URL["wac-title-16-head.html"]] = listing
    client.files[URL["wac-16.htm"]] = b"<html><body>Unavailable</body></html>"
    run = run_wac(conn, tmp_path, client, day=date(2026, 12, 29), errors=True)
    assert run.errors
    assert rows(conn, sql) == before


def test_a_wac_failed_section_parse_publishes_no_partial_changes(conn: Any, tmp_path: Path) -> None:
    """Finding 4: a malformed section in a chapter stops every change and event in that chapter."""
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    before = snapshot(conn)
    client.files[URL["wac-16-104-130.htm"]] = fixture("wac-16-104-130.htm").replace(
        b"Washington state standards for quality", b"Changed state standards for quality", 1
    )
    client.files[URL["wac-16-104-150.htm"]] = b"<html><body>not a section</body></html>"
    run = run_wac(conn, tmp_path, client, day=date(2026, 12, 29), force=True, errors=True)
    assert any(URL["wac-16-104-150.htm"] == e["where"] for e in run.errors)
    assert events(conn) == []
    assert snapshot(conn) == before


def test_a_removed_wac_chapter_and_its_references_are_reconciled(conn: Any, tmp_path: Path) -> None:
    """Finding 13: removing a chapter directory removes its sections and statute references."""
    client = FakeClient(source())
    run_wac(conn, tmp_path, client, "backfill")
    assert rows(conn, "select count(*) from core.rule_statute_refs where code = 'wac'") != [(0,)]
    client.files[URL["wac-title-16.html"]] = trim(
        fixture("wac-title-16.html"), lambda p: "%20%20%20TITLE" in p
    )
    run_wac(conn, tmp_path, client, day=date(2026, 12, 29))
    assert rows(
        conn,
        "select removed_at is not null from core.rule_nodes where cite = 'WAC 16-104'",
    ) == [(True,)]
    assert rows(
        conn,
        "select removed_at is not null from core.rule_nodes where cite = 'WAC 16-104-150'",
    ) == [(True,)]
    assert rows(conn, "select count(*) from core.rule_statute_refs where code = 'wac'") == [(0,)]
    assert rows(conn, "select section_count from core.rule_codes where code = 'wac'") == [(0,)]

    # Title 16 gives way to Title 17. An empty root no longer proves a removal (decision 0878).
    for name in ("wac-root.html", "wac-title-16.html", "wac-title-16-head.html", "wac-16.htm"):
        page = client.files.pop(URL[name]).decode("utf-8-sig")
        for old in ("%2016%20", "WAC  16 ", "Title 16 WAC", "WAC 16 TITLE"):
            page = page.replace(old, old.replace("16", "17"))
        client.files[URL[name].replace("%2016%20", "%2017%20")] = page.encode()
    run_wac(conn, tmp_path, client, day=date(2026, 12, 30))
    assert rows(
        conn,
        "select removed_at is not null from core.rule_nodes where cite = 'WAC 16'",
    ) == [(True,)]
