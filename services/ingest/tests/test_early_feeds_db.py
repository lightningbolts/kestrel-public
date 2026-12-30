"""PostgreSQL integration tests for state early floor feeds (K-874)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pg8000.dbapi
from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state, jurisdiction_id
from kestrel_ingest.benchmark.collect import collect
from kestrel_ingest.early_feeds.live import FEEDS, run_feed
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws.conftest import HOST, conn, scratch_db  # noqa: F401


def _seed_state(db_conn: Any, abbr: str, session_id_str: str, start: str, end: str | None) -> Any:
    ensure_state(db_conn, abbr)
    jid = jurisdiction_id(BY_ABBR[abbr])
    cur = db_conn.cursor()
    cur.execute(
        "insert into core.sessions"
        " (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)"
        " values (%s, %s, %s, 'regular', true, %s, %s) returning id",
        (jid, session_id_str, session_id_str, start, end),
    )
    sid = cur.fetchone()[0]
    db_conn.commit()
    return sid


def count_rows(db: Any, sql: str) -> int:
    cur = db.cursor()
    cur.execute(sql)
    return int(cur.fetchone()[0])


class _FakeClient:
    def __init__(self, responses: dict[str, tuple[Any, ...]]) -> None:
        self._responses = responses

    def get(self, url: str) -> Any:
        status, body, *media = self._responses[url]
        return SimpleNamespace(
            status=status, body=body, media_type=(media or ["application/xml"])[0]
        )


def test_early_feeds_db_end_to_end(conn: Any, scratch_db: Any, tmp_path: Any) -> None:  # noqa: F811
    de_jid = jurisdiction_id(BY_ABBR["de"])
    old_sid = _seed_state(conn, "de", "152", "2023-01-10", "2024-06-30")
    cur_sid = _seed_state(conn, "de", "154", "2027-01-12", None)
    cur = conn.cursor()
    # Same bill number in an old session and current session: lookup must pick current session.
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at) values"
        " (%s, %s, 'HB', 88, 'HB 88', 'Old', 'introduced', 'old', now()),"
        " (%s, %s, 'HB', 88, 'HB 88', 'Current', 'introduced', 'cur', now()) returning id",
        (de_jid, old_sid, de_jid, cur_sid),
    )
    rows = cur.fetchall()
    current_bill_id = rows[1][0]
    conn.commit()

    de_spec = next(f for f in FEEDS if f.state == "de")
    h_url = "https://legis.delaware.gov/RSSFeeds/HousePassedLegislation"
    s_url = "https://legis.delaware.gov/RSSFeeds/SenatePassedLegislation"
    empty = b"<rss version='2.0'><channel></channel></rss>"
    store = LocalRawStore(tmp_path)
    now = datetime(2027, 3, 19, 18, 0, tzinfo=UTC)

    # 1. Failed first poll must NOT mark feeds ready (P1-5).
    run_feed(conn, de_spec, _FakeClient({h_url: (500, b""), s_url: (500, b"")}), store, now)
    cur.execute("select count(*) from core.bill_events")
    assert cur.fetchone()[0] == 0

    # 2. First successful poll is backfill (silent, rule 5).
    run_feed(conn, de_spec, _FakeClient({h_url: (200, empty), s_url: (200, empty)}), store, now)
    cur.execute("select count(*) from core.bill_events")
    assert cur.fetchone()[0] == 0

    # K-899: an HTML page in place of a feed is the source's outage, so the run is partial,
    # not failed, and nothing changes.
    # The page production stored on 2026-12-19: a 200 "Page not found" served as text/html.
    page = (
        Path(__file__).parent / "fixtures/early_feeds/de_senate_page_not_found.html"
    ).read_bytes()
    html = (200, page, "text/html")
    stored = count_rows(conn, "select count(*) from ingest.raw_objects")
    run_feed(conn, de_spec, _FakeClient({h_url: html, s_url: (200, empty)}), store, now)
    cur.execute(
        "select status from ingest.runs where adapter = 'de-legis-passed' order by id desc limit 1"
    )
    assert cur.fetchone()[0] == "partial"
    cur.execute("select count(*) from core.bill_events")
    assert cur.fetchone()[0] == 0
    assert count_rows(conn, "select count(*) from ingest.raw_objects") == stored + 1  # rule 3
    # Both feeds an HTML page: nothing was read, so the run fails and freshness checks can see it.
    run_feed(conn, de_spec, _FakeClient({h_url: html, s_url: html}), store, now)
    cur.execute(
        "select status from ingest.runs where adapter = 'de-legis-passed' order by id desc limit 1"
    )
    assert cur.fetchone()[0] == "failed"
    # One feed down for over an hour is a lasting outage, not a blip: the run fails.
    later = now + timedelta(hours=2)
    run_feed(conn, de_spec, _FakeClient({h_url: html, s_url: (200, empty)}), store, now)
    run_feed(conn, de_spec, _FakeClient({h_url: html, s_url: (200, empty)}), store, later)
    cur.execute(
        "select status from ingest.runs where adapter = 'de-legis-passed' order by id desc limit 1"
    )
    assert cur.fetchone()[0] == "failed"
    # The feed comes back: the outage clock is cleared.
    run_feed(conn, de_spec, _FakeClient({h_url: (200, empty), s_url: (200, empty)}), store, later)
    cur.execute("select cursor from ingest.cursors where adapter = 'de-legis-passed'")
    assert "down_since" not in cur.fetchone()[0]
    # Malformed XML is still our failure, even beside an unchanged feed.
    bad = (200, b"<rss><channel>")
    run_feed(conn, de_spec, _FakeClient({h_url: (200, empty), s_url: bad}), store, now)
    cur.execute(
        "select status from ingest.runs where adapter = 'de-legis-passed' order by id desc limit 1"
    )
    assert cur.fetchone()[0] == "failed"

    # 3. Same-day passage in House and Senate emits 2 distinct events with raw_object_id.
    house_rss = (
        b"<rss version='2.0'><channel><item><title>HB 88 Clean Water</title>"
        b"<guid>de-h-88</guid><pubDate>Fri, 19 Mar 2027 16:00:00 -0400</pubDate>"
        b"</item></channel></rss>"
    )
    senate_rss = (
        b"<rss version='2.0'><channel><item><title>HB 88 Clean Water</title>"
        b"<guid>de-s-88</guid><pubDate>Fri, 19 Mar 2027 17:00:00 -0400</pubDate>"
        b"</item></channel></rss>"
    )
    res = run_feed(
        conn, de_spec, _FakeClient({h_url: (200, house_rss), s_url: (200, senate_rss)}), store, now
    )
    assert res["events"] == 2
    cur.execute(
        "select bill_id, payload->>'chamber_id', (payload->>'raw_object_id')::bigint"
        " from core.bill_events order by payload->>'chamber_id'"
    )
    ev_rows = cur.fetchall()
    assert len(ev_rows) == 2
    assert all(r[0] == current_bill_id for r in ev_rows)
    assert [r[1] for r in ev_rows] == ["de-lower", "de-upper"]
    assert all(r[2] is not None for r in ev_rows)

    # 4. Benchmark collect (as kestrel_ingest) captures both events with non-null fetched_at.
    ingest_conn = pg8000.dbapi.connect(
        host=HOST, database=scratch_db, user="kestrel_ingest", password="kestrel_ingest"
    )
    try:
        assert collect(ingest_conn) >= 2
        icur = ingest_conn.cursor()
        icur.execute(
            "select count(*) from ingest.latency_samples"
            " where adapter = 'de-legis-passed' and fetched_at is not null"
        )
        assert icur.fetchone()[0] == 2
    finally:
        ingest_conn.close()
