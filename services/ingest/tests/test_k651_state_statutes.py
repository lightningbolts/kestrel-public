"""K-651: the state code adapter interface, the West Virginia Code, parallel fetching, and the
single writer queue.

The parser tests replay recorded files from the live site (fixtures/k651_wv); no test calls the
source (rule 14). The database tests run as kestrel_normalizer inside a transaction that is
rolled back.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.statutes import parallel, store
from kestrel_ingest.statutes.states import FetchUnit, get_state, registry, wv

FIXTURES = Path(__file__).parent / "fixtures" / "k651_wv"
WV = "ocd-jurisdiction/country:us/state:wv/government"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class _Sitemap:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def get(self, url: str) -> RawObject:
        return RawObject(1, url, b"", self.payload)


def _plan() -> list[FetchUnit]:
    return wv.CODE.plan(_Sitemap(fixture("sitemap.xml")))


def test_the_registry_finds_the_state_module() -> None:
    assert get_state("wv") is wv.CODE
    assert registry()["wv"].jurisdiction_id == WV


def test_the_plan_names_chapters_articles_and_section_answers() -> None:
    units = _plan()
    kinds = [u.kind for u in units]
    assert kinds.count("chapter") >= 1
    assert kinds.count("articles") >= 1
    assert kinds.count("article") >= 1
    chapter = next(u for u in units if u.kind == "chapter")
    assert chapter.url == "https://code.wvlegislature.gov/1/"
    assert chapter.group == "W. Va. Code ch. 1"
    assert chapter.stamp == "2026-10-13"
    article = next(u for u in units if u.kind == "article")
    assert article.method == "POST"
    assert "get_all_sections" in article.url


def test_the_chapter_page_gives_its_heading() -> None:
    unit = next(u for u in _plan() if u.kind == "chapter")
    parsed = wv.CODE.parse(unit, fixture("chapter1.html"))
    assert len(parsed.nodes) == 1
    node = parsed.nodes[0]
    assert node.level == "chapter"
    assert node.cite == "W. Va. Code ch. 1"
    assert node.heading == "THE STATE AND ITS SUBDIVISIONS."
    assert node.parent_cite is None


def test_articles_are_listed_under_their_chapter() -> None:
    unit = next(u for u in _plan() if u.kind == "articles")
    parsed = wv.CODE.parse(unit, fixture("articles1.json"))
    assert len(parsed.nodes) == 8
    first = parsed.nodes[0]
    assert first.cite == "W. Va. Code § 1-1"
    assert first.parent_cite == "W. Va. Code ch. 1"
    assert first.heading == "LIMITS AND JURISDICTION"
    assert first.depth == 1


def test_one_article_answer_parses_every_section() -> None:
    unit = next(u for u in _plan() if u.kind == "article")
    parsed = wv.CODE.parse(unit, fixture("sections1-1.json"))
    assert len(parsed.nodes) == len(parsed.sections) == 6
    first = parsed.nodes[0]
    assert first.cite == "W. Va. Code § 1-1-1"
    assert first.parent_cite == "W. Va. Code § 1-1"
    assert first.heading == "Counties comprising state of West Virginia."
    assert first.official_url == "https://code.wvlegislature.gov/1-1-1/"
    section = parsed.sections[0]
    assert section.cite == first.cite
    assert section.body.startswith("The state of West Virginia includes all the territory")


def test_cites_in_bill_text_are_canonical() -> None:
    found = wv.CODE.cites_in_text(
        "W. Va. Code § 1-1-1 and section 5-1-2 of the West Virginia Code; see W.Va. Code § 1-1."
    )
    assert found == {
        "W. Va. Code § 1-1-1",
        "W. Va. Code § 5-1-2",
        "W. Va. Code § 1-1",
    }


def test_bare_section_signs_in_west_virginia_bills_are_cites() -> None:
    """K-663: West Virginia bills write "§17C-17-11 of the Code of West Virginia, 1931"."""
    found = wv.CODE.cites_in_text(
        "A BILL to amend and reenact §17C-17-11 of the Code of West Virginia, 1931, as amended; "
        "and to amend §§18-2-5 and 18-2-6 of said code; see also §5-1-2, effective in 2026."
    )
    assert found == {
        "W. Va. Code § 17C-17-11",
        "W. Va. Code § 18-2-5",
        "W. Va. Code § 18-2-6",
        "W. Va. Code § 5-1-2",
    }
    # A year or a bare number after a section sign is not a code cite.
    assert wv.CODE.cites_in_text("§ 2026 and § 12") == set()


# --- the database ------------------------------------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def _bill(conn: Any, session: str, number: int) -> tuple[str, str]:
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'regular', true, '2026-01-14', '2026-12-31')"
        " on conflict do nothing",
        (WV, session, session + " Regular Session"),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        (WV, session),
    )
    session_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at) values (%s, %s, 'HB', %s, %s, 'Code cleanup',"
        " 'introduced', '\\x00', now()) returning id",
        (WV, session_id, number, f"HB {number}"),
    )
    bill = cur.fetchone()[0]
    cur.execute(
        "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)"
        " values (%s, 'v1', 'Introduced', 1, 'https://code.wvlegislature.gov/') returning id",
        (bill,),
    )
    return str(bill), str(cur.fetchone()[0])


def test_the_same_payload_twice_writes_no_new_statutes(conn: Any) -> None:
    ensure_state(conn, "wv")
    run = Run(conn, wv.CODE.source, "live", WV, commit_every=None)
    unit = next(u for u in _plan() if u.kind == "article")
    parsed = wv.CODE.parse(unit, fixture("sections1-1.json"))
    nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes]
    sections = [(section, unit.url, None) for section in parsed.sections]
    assert store.upsert_nodes_batch(conn, WV, nodes, run.id) == {
        "added": 6,
        "changed": 0,
        "unchanged": 0,
    }
    first, _ = store.record_statutes_batch(conn, WV, sections, run.id)
    assert first == {"added": 6, "changed": 0, "unchanged": 0}
    second, touched = store.record_statutes_batch(conn, WV, sections, run.id)
    assert second == {"added": 0, "changed": 0, "unchanged": 6}
    assert touched == set()
    cur = conn.cursor()
    cur.execute("select count(*) from core.statutes where jurisdiction_id = %s", (WV,))
    assert cur.fetchone()[0] == 6


def test_a_bill_section_citing_the_code_links_to_it(conn: Any) -> None:
    ensure_state(conn, "wv")
    bill, version = _bill(conn, "2026", 4101)
    body = "Sec. 1. W. Va. Code § 1-1-1 is amended to read as follows:\n..."
    conn.cursor().execute(
        "insert into core.bill_version_sections (version_id, ordinal, heading, change_kind,"
        " body, char_start, char_end) values (%s, 1, 'Sec. 1.', 'amend', %s, 0, %s)",
        (version, body, len(body)),
    )
    assert store.refresh_links(conn, WV)["links_added"] == 1
    cur = conn.cursor()
    cur.execute(
        "select cite, kind from core.statute_bill_links where bill_id = %s order by cite",
        (bill,),
    )
    assert [tuple(r) for r in cur.fetchall()] == [("W. Va. Code § 1-1-1", "amends")]
    # A second pass with no change writes nothing.
    assert store.refresh_links(conn, WV) == {"links_added": 0, "links_deleted": 0}


# --- parallel fetching and the writer queue ----------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.lock = threading.Lock()

    def advance_to(self, when: float) -> float:
        with self.lock:
            self.now = max(self.now, when)
            return self.now


def test_hosts_fetch_concurrently_and_each_host_stays_at_one_a_second() -> None:
    clock = _Clock()
    next_free: dict[str, float] = {}
    calls: list[tuple[str, float]] = []
    lock = threading.Lock()
    # Each host's nth request waits for the other host's nth, so the hosts must run side by
    # side: a loader that ran them in turn would break the barrier. A short sleep left it to luck.
    together = threading.Barrier(2, timeout=10)

    def fetch(unit: FetchUnit) -> str:
        together.wait()
        with lock:
            start = clock.advance_to(next_free.get(unit.host, 0.0))
            next_free[unit.host] = start + 1.0
            calls.append((unit.host, start))
        return unit.url

    units = [FetchUnit(url=f"https://a.test/{i}", kind="x") for i in range(3)] + [
        FetchUnit(url=f"https://b.test/{i}", kind="x") for i in range(3)
    ]
    got = list(parallel.fetch_all(units, fetch, hosts_parallel=0))
    assert len(got) == 6
    for host in ("a.test", "b.test"):
        times = sorted(t for h, t in calls if h == host)
        assert times == [0.0, 1.0, 2.0]
    # Both hosts sent their first request at the same instant: the hosts ran side by side.
    assert sum(1 for _, t in calls if t == 0.0) == 2


def test_the_writer_never_has_more_than_db_concurrency_jurisdictions() -> None:
    for limit in (1, 2):
        active: set[str] = set()
        most = 0
        guard = threading.Lock()

        def apply(job: str, *, guard: Any = guard, active: set[str] = active) -> None:
            nonlocal most
            with guard:
                active.add(job)
                most = max(most, len(active))
            time.sleep(0.03)
            with guard:
                active.discard(job)

        writer = parallel.WriterQueue(apply, limit)
        for key in ("wa", "wv", "us", "or"):
            writer.submit(key, key)
        writer.close()
        assert most == limit


def test_fetch_all_never_drops_a_result_and_ends_with_fewer_workers_than_hosts() -> None:
    """K-661: the reader stops only after every worker's end marker, so no result is lost."""
    units = [FetchUnit(url=f"https://h{h}.test/{i}", kind="x") for h in range(5) for i in range(4)]

    def fetch(unit: FetchUnit) -> str:
        time.sleep(0.0005)
        return unit.url

    for _ in range(50):
        got = list(parallel.fetch_all(units, fetch, hosts_parallel=0))
        assert sorted(url for _, url in got) == sorted(u.url for u in units)
    got = list(parallel.fetch_all(units, fetch, hosts_parallel=2))
    assert len(got) == len(units)
