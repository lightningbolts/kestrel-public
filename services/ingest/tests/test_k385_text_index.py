"""K-385 (decision 0448): the bill text search index, `core.bill_text_search`.

Recorded Washington bill PDFs (tests/fixtures/wa_text, wa_enacted) and a Louisiana daily digest
long enough to make several chunks (tests/fixtures/la_legis) are read and published as the text
fetch job does; the trigger on core.bill_versions queues the index jobs, and
`search_index.run_jobs` and `search_index.backfill` fill the index. Searches run the same
`websearch_to_tsquery` the web app's query does (apps/web/lib/data/textSearch.ts).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from fast.kit import count
from fast.test_k248_bulk_text_db import seed
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import search_index
from kestrel_ingest.text.fetch import publish_text, read_text
from kestrel_ingest.text.search_index import (
    CHUNK_WORDS,
    MAX_CHUNKS,
    OVERLAP_WORDS,
    Version,
    chunks,
    label_stage,
    latest_with_text,
    order_versions,
)
from wa_wslws.conftest import HOST, conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
WA = "ocd-jurisdiction/country:us/state:wa/government"
SESSION = ("2025-2026", "2025-01-13", "2026-12-31")
PDF = {
    "1128": FIXTURES / "wa_text/2025-26/1128/1128.pdf",
    "1128-S": FIXTURES / "wa_text/2025-26/1128/1128-S.pdf",
    "2215": FIXTURES / "wa_enacted/2215-S2.SL.pdf",
    "6246": FIXTURES / "wa_enacted/6246.SL.pdf",
    "digest": FIXTURES / "la_legis/daily-26RS-h0512.pdf",
}
URL = {k: f"https://lawfilesext.leg.wa.gov/test/{p.name}" for k, p in PDF.items()}


def _text(key: str) -> Any:
    return read_text(URL[key], PDF[key].read_bytes(), "application/pdf")


# --- Chunks and version order (no database) -----------------------------------------------------


def test_a_short_text_is_one_chunk_and_an_empty_one_none() -> None:
    assert chunks("  An act relating to water.\n") == [(2, 27)]
    assert chunks(" \n ") == []


def test_long_text_chunks_overlap_and_stop_at_the_cap() -> None:
    words = [f"w{i}" for i in range(CHUNK_WORDS * 2 + 10)]
    text = " ".join(words)
    got = chunks(text)
    assert len(got) == 3
    first = text[got[0][0] : got[0][1]].split()
    second = text[got[1][0] : got[1][1]].split()
    assert len(first) == CHUNK_WORDS and first[0] == "w0"
    # The second chunk starts OVERLAP_WORDS words before the first one ends.
    assert second[:OVERLAP_WORDS] == first[-OVERLAP_WORDS:]
    assert text[got[-1][0] : got[-1][1]].split()[-1] == words[-1]
    huge = " ".join(["x"] * (CHUNK_WORDS * (MAX_CHUNKS + 5)))
    assert len(chunks(huge)) == MAX_CHUNKS


def test_label_stage_matches_the_bill_page() -> None:
    # The cases of apps/web/test/k319-honest-text.test.tsx (labelStage).
    assert label_stage("Introduced in House") == 0
    assert label_stage("Reported in Senate") == 1
    assert label_stage("2SHB") == 1
    assert label_stage("E2SSB") == 2
    assert label_stage("Engrossed in House") == 2
    assert label_stage("Enrolled Bill") == 3
    assert label_stage("Public Law") == 4
    assert label_stage("Chaptered") == 4
    assert label_stage("House floor amendment 1") is None


def _v(i: int, label: str, day: str | None, text: bool = True) -> Version:
    d = date.fromisoformat(day) if day else None
    return Version(f"v{i}", "b", label, i, d, b"x" if text else None, "k" if text else None)


def test_latest_is_the_bill_pages_newest_version_with_text() -> None:
    # H.R. 1 (decision 0392): the undated Enrolled Bill sorts after Reported, Public Law last.
    listed = [
        _v(1, "Introduced in House", "2025-07-14"),
        _v(2, "Engrossed in House", "2025-09-03"),
        _v(3, "Received in Senate", "2025-09-04"),
        _v(4, "Reported in Senate", "2025-10-01"),
        _v(5, "Enrolled Bill", None),
    ]
    assert [v.label for v in order_versions(listed)][-1] == "Enrolled Bill"
    law = [*listed[:4], _v(5, "Public Law", "2025-12-12"), _v(6, "Enrolled Bill", None)]
    assert [v.label for v in order_versions(law)][-2:] == ["Enrolled Bill", "Public Law"]
    assert latest_with_text(law) == "v5"
    # A newest version with no text yet leaves the one before it as the latest.
    assert latest_with_text([*listed[:4], _v(5, "Enrolled Bill", None, text=False)]) == "v4"
    assert latest_with_text([_v(1, "Introduced", None, text=False)]) is None


def test_the_long_fixture_needs_several_chunks() -> None:
    # 13,001 words: four chunks, each under Postgres's 16,383 positions.
    got = chunks(_text("digest").text)
    assert len(got) == 4


# --- The index on the database ------------------------------------------------------------------


def _seed(db: Any) -> dict[str, str]:
    """Bill 1128 with two versions, bills 2215, 6246 and a digest with one each. Version ids by
    fixture key."""
    by_url = seed(
        db,
        "wa",
        WA,
        SESSION,
        [
            ("HB", 1128, "wa-lower", (URL["1128"], URL["1128-S"])),
            ("HB", 2215, "wa-lower", URL["2215"]),
            ("SB", 6246, "wa-upper", URL["6246"]),
            ("HB", 9999, "wa-lower", URL["digest"]),
        ],
    )
    ids = {k: by_url[u] for k, u in URL.items()}
    # The commit numbers versions by source key; 1128-S is the substitute, after the original.
    cur = db.cursor()
    for key, n in (("1128", 1), ("1128-S", 2)):
        cur.execute("update core.bill_versions set ordinal = %s where id = %s", (n, ids[key]))
    db.commit()
    return ids


def _bill(db: Any, version_id: str) -> str:
    cur = db.cursor()
    cur.execute("select bill_id::text from core.bill_versions where id = %s", (version_id,))
    (b,) = cur.fetchone()
    db.commit()
    return str(b)


def _publish(db: Any, raw: LocalRawStore, ids: dict[str, str], key: str, **kw: Any) -> None:
    text = kw.pop("text", None) or _text(key)
    publish_text(
        db,
        raw,
        bill_id=_bill(db, ids[key]),
        version_id=ids[key],
        url=URL[key],
        text=text,
        source_object_key=None,
        **kw,
    )


def _find(db: Any, q: str, latest_only: bool = False) -> set[str]:
    """The versions whose text matches, as the web app's query asks."""
    cur = db.cursor()
    cur.execute(
        "select distinct version_id::text from core.bill_text_search"
        " where doc @@ websearch_to_tsquery('english', %s) and (not %s or latest)",
        (q, latest_only),
    )
    found = {str(r[0]) for r in cur.fetchall()}
    db.commit()
    return found


def _rows(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select version_id::text, chunk, latest, text_sha256, indexed_at"
        " from core.bill_text_search order by 1, 2"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return rows


@pytest.fixture
def indexed(conn: Any, store: LocalRawStore) -> dict[str, str]:  # noqa: F811
    ids = _seed(conn)
    for key in ("1128", "1128-S", "2215", "6246", "digest"):
        _publish(conn, store, ids, key)
    done = search_index.run_jobs(conn, store)
    assert done.get("done", 0) >= 5 and not done.get("dead") and not done.get("pending")
    return ids


def test_publishing_text_queues_the_bills_index_job(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    ids = _seed(conn)
    _publish(conn, store, ids, "2215")
    assert (
        count(
            conn,
            "select count(*) from ingest.jobs where kind = 'index_text' and status = 'pending'"
            " and payload ->> 'bill_id' = %s",
            _bill(conn, ids["2215"]),
        )
        == 1
    )


def test_indexed_text_is_found_by_word_and_phrase_and_not_by_a_missing_word(
    conn: Any,  # noqa: F811
    indexed: dict[str, str],
) -> None:
    text = _text("2215").text
    assert "noncompetition" not in text.lower()
    # A word in another form than the text's ("fuel" for "fuels") matches, as English stems.
    assert indexed["2215"] in _find(conn, "fuel")
    assert indexed["2215"] not in _find(conn, "noncompetition")
    assert indexed["2215"] not in _find(conn, "fuel noncompetition")
    # A phrase from the bill matches it; the same words in another order do not.
    assert "metric tons" in text
    assert indexed["2215"] in _find(conn, '"metric tons"')
    assert indexed["2215"] not in _find(conn, '"tons metric"')
    # No text is stored: only lexemes and positions.
    cur = conn.cursor()
    cur.execute(
        "select column_name from information_schema.columns"
        " where table_schema = 'core' and table_name = 'bill_text_search'"
        " and data_type in ('text', 'character varying')"
    )
    assert {r[0] for r in cur.fetchall()} == {"stage"}
    conn.commit()


def ids_of(ids: dict[str, str], *keys: str) -> set[str]:
    return {ids[k] for k in keys}


def test_a_phrase_past_the_first_chunk_and_across_a_cut_is_found(
    conn: Any,  # noqa: F811
    indexed: dict[str, str],
) -> None:
    text = _text("digest").text
    spans = chunks(text)
    assert count(
        conn, "select count(*) from core.bill_text_search where version_id = %s", indexed["digest"]
    ) == len(spans)
    # The three words that straddle the first cut.
    first_end = spans[0][1]
    before = text[:first_end].split()[-2:]
    after = text[first_end:].split()[:1]
    phrase = " ".join(before + after)
    assert indexed["digest"] in _find(conn, f'"{phrase}"')
    # Words from the last chunk, far past position 16,383 of the whole text.
    tail = " ".join(text[spans[-1][0] : spans[-1][1]].split()[-6:-3])
    assert indexed["digest"] in _find(conn, f'"{tail}"')


def test_only_the_newest_version_is_latest(conn: Any, indexed: dict[str, str]) -> None:  # noqa: F811
    cur = conn.cursor()
    cur.execute("select version_id::text, bool_and(latest) from core.bill_text_search group by 1")
    latest = {str(v) for v, flag in cur.fetchall() if flag}
    conn.commit()
    assert indexed["1128-S"] in latest and indexed["1128"] not in latest
    assert ids_of(indexed, "2215", "6246", "digest") <= latest


def test_a_second_run_writes_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    indexed: dict[str, str],
) -> None:
    before = _rows(conn)
    c = search_index.backfill(conn, store)
    assert (c.indexed, c.updated, c.dropped, c.failed) == (0, 0, 0, 0)
    assert c.same == 5
    assert _rows(conn) == before


def test_a_removed_version_drops_out_and_the_latest_moves(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    indexed: dict[str, str],
) -> None:
    newest = indexed["1128-S"]
    cur = conn.cursor()
    cur.execute("update core.bill_versions set removed_at = now() where id = %s", (newest,))
    conn.commit()
    # The trigger dropped its rows at once, before any job ran.
    assert (
        count(conn, "select count(*) from core.bill_text_search where version_id = %s", newest) == 0
    )
    search_index.run_jobs(conn, store)
    assert newest not in _find(conn, "child OR care OR state")
    assert indexed["1128"] in _find(conn, "state", latest_only=True)


def test_a_changed_text_is_indexed_again(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    indexed: dict[str, str],
) -> None:
    old = _text("6246")
    new = replace(
        old, text=old.text + "\nNEW SECTION. Sec. 99. Zanzibarian pelicans are protected."
    )
    _publish(conn, store, indexed, "6246", text=new, replace=True)
    search_index.run_jobs(conn, store)
    assert indexed["6246"] in _find(conn, '"zanzibarian pelicans"')
    cur = conn.cursor()
    cur.execute(
        "select distinct t.text_sha256 = v.text_sha256 from core.bill_text_search t"
        " join core.bill_versions v on v.id = t.version_id where v.id = %s",
        (indexed["6246"],),
    )
    assert [r[0] for r in cur.fetchall()] == [True]
    conn.commit()


def test_the_backfill_fills_an_empty_index_and_writes_no_event(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    scratch_db: str,  # noqa: F811
) -> None:
    ids = _seed(conn)
    for key in ("1128", "1128-S", "2215"):
        _publish(conn, store, ids, key)
    su = pg8000.dbapi.connect(host=HOST, database=scratch_db, user="kestrel", password="kestrel")
    try:
        count(
            su,
            "with d as (delete from ingest.jobs where kind = 'index_text' returning 1)"
            " select count(*) from d",
        )
        deliveries = count(
            su,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
        events = count(conn, "select count(*) from core.bill_events")
        dry = search_index.backfill(conn, store, dry_run=True)
        assert (dry.indexed, dry.chunks) == (3, 0)
        assert count(conn, "select count(*) from core.bill_text_search") == 0
        c = search_index.backfill(conn, store, jurisdiction=WA, batch=2)
        assert (c.indexed, c.failed) == (3, 0)
        assert ids_of(ids, "1128", "1128-S", "2215") <= _find(conn, "state")
        assert count(conn, "select count(*) from core.bill_events") == events
        assert (
            count(
                su,
                "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
            )
            == deliveries
        )
        # Indexing queues nothing: no index job, no summary, no event.
        assert count(conn, "select count(*) from ingest.jobs where kind = 'index_text'") == 0
    finally:
        su.close()


def test_a_bill_whose_versions_change_mid_index_is_left_for_its_own_job(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    ids = _seed(conn)
    _publish(conn, store, ids, "2215")

    other = conn.cursor()
    bill = _bill(conn, ids["2215"])
    plan_reads: list[str] = []

    class Remove:
        def get(self, key: str) -> bytes:
            plan_reads.append(key)
            other.execute(
                "update core.bill_versions set removed_at = now() where id = %s", (ids["2215"],)
            )
            conn.commit()
            return store.get(key)

    c = search_index.index_bills(conn, Remove(), [bill], threads=1)
    assert plan_reads and c.skipped == 1 and c.indexed == 0
    assert count(conn, "select count(*) from core.bill_text_search") == 0


def test_the_bills_stage_follows_it_and_a_removed_bill_drops_out(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    indexed: dict[str, str],
) -> None:
    bill = _bill(conn, indexed["2215"])
    cur = conn.cursor()
    cur.execute("update core.bills set stage = 'enacted' where id = %s", (bill,))
    conn.commit()
    assert (
        count(
            conn,
            "select count(*) from core.bill_text_search where bill_id = %s and stage = 'enacted'",
            bill,
        )
        == count(conn, "select count(*) from core.bill_text_search where bill_id = %s", bill)
        > 0
    )
    # The copied stage is what the index job would write: a run changes nothing.
    c = search_index.backfill(conn, store)
    assert (c.indexed, c.updated, c.dropped) == (0, 0, 0)

    cur.execute("update core.bills set removed_at = now() where id = %s", (bill,))
    conn.commit()
    assert count(conn, "select count(*) from core.bill_text_search where bill_id = %s", bill) == 0
    search_index.run_jobs(conn, store)
    assert indexed["2215"] not in _find(conn, "fuel")

    cur.execute("update core.bills set removed_at = null where id = %s", (bill,))
    conn.commit()
    search_index.run_jobs(conn, store)
    assert indexed["2215"] in _find(conn, "fuel")
