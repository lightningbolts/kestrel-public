"""K-54: detailed summaries and related bills, over the recorded HB 1128 (2025-26) text
(decision 0065). The model is a fake; nothing here calls a live API (rule 14).

Related bills use the real extracted text of HB 1128's versions, plus a few bills made from it in
the test: an Oregon copy with a few words changed (model legislation), a Washington bill with the
original version's text, and an unrelated Oregon bill.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import detail, related
from kestrel_ingest.text.worker import run

from .conftest import FakeModel, FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions

OR = "ocd-jurisdiction/country:us/state:or/government"
WA_ID = "ocd-jurisdiction/country:us/state:wa/government"
PENDING_RELATED = (
    f"select count(*) from ingest.jobs where kind = '{related.KIND}' and status = 'pending'"
)


def _fetched(conn: Any, store: LocalRawStore, model: FakeModel | None) -> dict[str, str]:
    _load_bill(conn, store)
    run(conn, store, FixtureFetcher(), model)
    return _versions(conn)


# ---- Detailed summaries ----------------------------------------------------------------------


def _details(conn: Any) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select version_id::text, prompt_version, model, body, input_chars, text_chars, created_at"
        " from core.detailed_summaries order by version_id",
    )


def test_each_version_with_text_gets_one_detailed_summary(conn: Any, store: LocalRawStore) -> None:
    model = FakeModel()
    versions = _fetched(conn, store, model)
    rows = _details(conn)
    assert {r[0] for r in rows} == set(versions.values())
    assert len(model.json_prompts) == len(versions)
    for _vid, prompt_version, name, body, input_chars, text_chars, _ in rows:
        assert prompt_version == detail.DETAIL_PROMPT_VERSION and name == "fake-model"
        body = body if isinstance(body, dict) else json.loads(body)
        # Only the known parts are kept; the model's extra key is dropped.
        assert set(body) == {"overview", "changes", "affected", "money", "dates", "sections"}
        assert body["sections"] == [
            {"section": "Sec. 1", "cite": "RCW 59.12.040", "change": "Adds notice."}
        ]
        assert 0 < input_chars <= text_chars and input_chars <= detail.MAX_INPUT_CHARS
    assert all("HB 1128" in p and "Washington" in p for p in model.json_prompts)

    # Idempotency: the same jobs again ask the model nothing and write nothing.
    before = _details(conn)
    cur = conn.cursor()
    for vid in versions.values():
        assert detail.queue_detail(cur, vid) == 1  # the done jobs no longer hold the dedupe key
    conn.commit()
    counts = run(conn, store, FixtureFetcher(), model)
    assert counts == {"done": len(versions)}
    assert len(model.json_prompts) == len(versions)
    assert _details(conn) == before


def test_detail_jobs_wait_without_a_model_and_respect_the_caps(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    versions = _fetched(conn, store, None)
    waiting = _rows(
        conn,
        "select count(*) from ingest.jobs where kind = %s and status = 'pending'",
        (detail.KIND,),
    )
    assert waiting == [(len(versions),)]
    assert _details(conn) == []

    # The per-run cap: two jobs per worker run.
    monkeypatch.setenv("DETAIL_SUMMARY_RUN_LIMIT", "2")
    model = FakeModel()
    counts = run(conn, store, FixtureFetcher(), model)
    assert len(_details(conn)) == 2 and len(model.json_prompts) == 2
    assert counts.get("done", 0) >= 2

    # The daily limit counts rows written in the last 24 hours.
    assert detail.allowance(conn, daily=3, per_run=25) == 1
    assert detail.allowance(conn, daily=2, per_run=25) == 0
    monkeypatch.setenv("DETAIL_SUMMARY_DAILY_LIMIT", "2")
    run(conn, store, FixtureFetcher(), model)
    assert len(_details(conn)) == 2  # over the day's budget: nothing more, the rest still wait
    left = _rows(
        conn,
        "select count(*) from ingest.jobs where kind = %s and status = 'pending'",
        (detail.KIND,),
    )
    assert left == [(len(versions) - 2,)]


def test_a_version_without_text_is_a_permanent_failure(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    vid = next(iter(_versions(conn).values()))
    with pytest.raises(PermanentJobError):
        detail.summarize_detail(conn, store, FakeModel(), vid)


def test_clean_keeps_known_parts_and_caps_them() -> None:
    with pytest.raises(ValueError):
        detail.clean(["not", "an", "object"])
    with pytest.raises(ValueError):
        detail.clean({"overview": "  ", "changes": ["x"]})
    out = detail.clean(
        json.dumps(
            {
                "overview": "Does   a thing.",
                "changes": ["a" * 2000, "", 7] + [f"c{i}" for i in range(20)],
                "money": "not a list",
                "sections": [{"section": "Sec. 2", "change": "Repeals it.", "cite": ""}, "bad"],
            }
        )
    )
    assert out["overview"] == "Does a thing."
    assert len(out["changes"]) == detail.MAX_ITEMS
    assert len(out["changes"][0]) == detail.MAX_ITEM_CHARS
    assert out["money"] == [] and out["affected"] == [] and out["dates"] == []
    assert out["sections"] == [{"section": "Sec. 2", "cite": None, "change": "Repeals it."}]


# ---- Related bills ---------------------------------------------------------------------------


def _text_of(conn: Any, store: LocalRawStore, version_id: str) -> str:
    [(key,)] = _rows(
        conn, "select text_object_key from core.bill_versions where id = %s", (version_id,)
    )
    return store.get(key).decode()


def _add_bill(
    conn: Any, store: LocalRawStore, jurisdiction: str, session: str, number: int, text: str
) -> str:
    body = text.encode()
    key = f"text/test/{hashlib.sha256(body).hexdigest()}.txt"
    store.put(key, body, "text/plain")
    cur = conn.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at)"
        " values (%s, %s, 'SB', %s, %s, 'A test bill', 'introduced', '\\x00', now()) returning id",
        (jurisdiction, session, number, f"SB {number}"),
    )
    bill = str(cur.fetchone()[0])
    cur.execute(
        "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url,"
        " text_sha256, text_object_key) values (%s, 'v1', 'Introduced', 1, %s, %s, %s)",
        (bill, f"https://example.test/{number}.pdf", hashlib.sha256(body).digest(), key),
    )
    related.queue_related(cur, bill)
    conn.commit()
    return bill


def _related(conn: Any) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select bill_id::text, related_bill_id::text, same_jurisdiction, rank, similarity,"
        " version_id::text, related_version_id::text, method, computed_at"
        " from core.related_bills order by 1, 3, 4",
    )


def test_related_bills_by_shared_text(conn: Any, store: LocalRawStore) -> None:
    versions = _fetched(conn, store, None)
    [(hb1128, wa_session)] = _rows(
        conn, "select id::text, session_id::text from core.bills where base_number = 1128"
    )
    # The newest print with text (the session law), which the job compares.
    [(newest_id,)] = _rows(
        conn,
        "select id::text from core.bill_versions where bill_id = %s and text_object_key is not null"
        " order by ordinal desc limit 1",
        (hb1128,),
    )
    assert newest_id in versions.values()
    newest = _text_of(conn, store, newest_id)
    cur = conn.cursor()
    cur.execute(
        "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
        " values (%s, 'state', 'Oregon', 'or', 'America/Los_Angeles',"
        " 'Oregon Legislative Assembly')"
        " on conflict do nothing",
        (OR,),
    )
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '2025R1', '2025 Regular Session', 'regular', true) returning id",
        (OR,),
    )
    or_session = str(cur.fetchone()[0])
    conn.commit()

    # Oregon's copy changes the state's name and a few words: model legislation.
    copy = newest.replace("Washington", "Oregon").replace("department", "agency", 3)
    or_copy = _add_bill(conn, store, OR, or_session, 10, copy)
    # A Washington companion bill: the same text with one more section.
    twin = newest + "\nNEW SECTION. Sec. 99. This act takes effect on January 1 of next year.\n"
    wa_twin = _add_bill(conn, store, WA_ID, wa_session, 5900, twin)
    words = " ".join(f"word{i} other{i % 7} thing{i % 13}" for i in range(3000))
    or_unrelated = _add_bill(conn, store, OR, or_session, 11, words)
    run(conn, store, FixtureFetcher(), None)

    rows = _related(conn)
    by_bill: dict[str, dict[str, tuple[Any, ...]]] = {}
    for r in rows:
        by_bill.setdefault(r[0], {})[r[1]] = r
    # HB 1128 lists the Oregon copy in other states and the Washington twin in its own state.
    mine = by_bill[hb1128]
    assert set(mine) == {or_copy, wa_twin}
    assert mine[or_copy][2] is False and mine[or_copy][3] == 1 and mine[or_copy][4] > 0.5
    assert mine[wa_twin][2] is True and mine[wa_twin][3] == 1
    assert mine[or_copy][5] == newest_id  # compared from the newest version
    # They list it back, and the unrelated bill has no list and is on none.
    assert hb1128 in by_bill[or_copy] and hb1128 in by_bill[wa_twin]
    assert or_unrelated not in by_bill
    assert all(or_unrelated != r[1] for r in rows)
    assert all(r[7] == related.MINHASH_VERSION for r in rows)
    assert _rows(conn, PENDING_RELATED) == [(0,)]

    # Idempotency: every bill again writes nothing and queues nothing more.
    sigs = _rows(
        conn, "select bill_id, version_id, signature, bands, created_at from core.bill_minhash"
    )
    for bill in (hb1128, or_copy, wa_twin, or_unrelated):
        assert related.related_bills(conn, store, bill) == 0
    assert _related(conn) == rows
    assert (
        _rows(
            conn, "select bill_id, version_id, signature, bands, created_at from core.bill_minhash"
        )
        == sigs
    )
    assert _rows(conn, PENDING_RELATED) == [(0,)]


def test_minhash_estimates_overlap_and_is_stable() -> None:
    base = [f"w{i}" for i in range(4000)]
    a = " ".join(base)
    b = " ".join(base[:3000] + [f"x{i}" for i in range(1000)])
    sa, sb = related.shingles(a), related.shingles(b)
    true = len(sa & sb) / len(sa | sb)
    est = related.similarity(related.signature(sa), related.signature(sb))
    assert abs(est - true) < 0.12
    assert related.signature(sa) == related.signature(related.shingles(a))
    assert len(related.bands(related.signature(sa))) == related.BANDS
    assert related.shingles("") == set()
    assert len(related.shingles("too short")) == 1


def test_backfill_queues_what_is_missing_once(conn: Any, store: LocalRawStore) -> None:
    from kestrel_ingest.text.backfill import due_extras, queue_extras

    _fetched(conn, store, None)
    [(newest_id, bill)] = _rows(
        conn,
        "select v.id::text, v.bill_id::text from core.bill_versions v"
        " join core.bills b on b.id = v.bill_id where b.base_number = 1128"
        " order by v.ordinal desc limit 1",
    )
    # The newest version has no detailed summary yet; its live job still waits, so none is new.
    assert due_extras(conn, "detail", None, None) == [newest_id]
    assert queue_extras(conn, "detail", [newest_id]) == 0
    # The related job ran in the first pass, so every bill with text has its signature.
    assert due_extras(conn, "related", None, None) == []
    cur = conn.cursor()
    cur.execute("delete from core.bill_minhash")
    conn.commit()
    assert due_extras(conn, "related", WA_ID, None) == [bill]
    assert queue_extras(conn, "related", [bill]) == 1
    assert queue_extras(conn, "related", [bill]) == 0


def test_backfill_queues_in_batches_once(conn: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    # Batched inserts (one statement per BATCH versions) queue each version once, and a second
    # run over the same versions queues nothing.
    from kestrel_ingest.text import backfill

    monkeypatch.setattr(backfill, "BATCH", 2)
    ids = [f"00000000-0000-0000-0000-00000000000{i}" for i in range(5)]
    assert backfill.queue(conn, ids) == 5
    assert backfill.queue(conn, ids) == 0
    cur = conn.cursor()
    cur.execute(
        "select count(*) from ingest.jobs where kind = 'fetch_text' and dedupe_key = any(%s)",
        ([f"fetch_text:{i}" for i in ids],),
    )
    assert cur.fetchone()[0] == 5
