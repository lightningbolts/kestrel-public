"""Policy matching uses real pgvector and a deterministic CPU stand-in, never a download."""

from contextlib import closing
from typing import Any

import pg8000.dbapi
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import backfill, embeddings
from wa_wslws.conftest import HOST

from .test_k54_jobs import OR, WA_ID, _add_bill, _fetched
from .test_text_jobs import _rows


class Fake:
    calls = 0

    def embed(self, text: str) -> list[float]:
        self.calls += 1
        return [1.0, float(text.split()[-1])] + [0.0] * 382


def test_prefix() -> None:
    assert embeddings.prefix(" A  title ", "one\ntwo") == "A title one two"
    assert len(embeddings.prefix("Title", "word " * 5000).split()) == 351


def test_policy_matches(conn: Any, store: LocalRawStore, scratch_db: str) -> None:
    _fetched(conn, store, None)
    [(session,)] = _rows(conn, "select session_id::text from core.bills where base_number=1128")
    assert _rows(conn, "select count(*) from ingest.jobs where kind='embed_bill'") == [(1,)]
    _rows(
        conn,
        """insert into core.jurisdictions (id,kind,name,abbr,timezone,legislature_name)
        values (%s,'state','Oregon','or','America/Los_Angeles','Oregon') on conflict do nothing
        returning id""",
        (OR,),
    )
    [(other,)] = _rows(
        conn,
        """insert into core.sessions
        (jurisdiction_id,identifier,name,kind,bill_numbering)
        values (%s,'2025R1','2025','regular',true) returning id::text""",
        (OR,),
    )
    center = _add_bill(conn, store, WA_ID, session, 6100, "center 0")
    model = Fake()
    with closing(
        pg8000.dbapi.connect(
            host=HOST, database=scratch_db, user="kestrel_ml", password="kestrel_ml"
        )
    ) as ml:
        groups = []
        for state, sid in [(WA_ID, session), (OR, other)]:
            ids = []
            for i in range(12):
                bill = _add_bill(conn, store, state, sid, 6200 + i, f"bill {0.02 * (i + 1)}")
                embeddings.process(ml, store, model, bill)
                ids.append(bill)
            groups.append(ids)
            # Even a reverse shared-text row rules out the closest match.
            _rows(
                conn,
                """insert into core.related_bills
                (bill_id,related_bill_id,same_jurisdiction,rank,similarity,
                 version_id,related_version_id,method)
                select a.bill_id,b.bill_id,%s,1,0.5,a.id,b.id,'test'
                from core.bill_versions a,core.bill_versions b
                where a.bill_id=%s and b.bill_id=%s returning bill_id""",
                (state == WA_ID, ids[0], center),
            )
        embeddings.process(ml, store, model, center)
        sql = """select related_bill_id::text,rank,computed_at from ml.policy_matches
                 where bill_id=%s order by same_jurisdiction desc,rank"""
        rows = _rows(ml, sql, (center,))
        assert [(b, r) for b, r, _ in rows] == [
            (b, r) for group in groups for r, b in enumerate(group[1:11], 1)
        ]
        calls = model.calls
        embeddings.process(ml, store, model, center)
        embeddings.process(ml, store, model, center, recheck=True)
        assert model.calls == calls
        assert _rows(ml, sql, (center,)) == rows
        rechecks = "select payload->>'bill_id' from ingest.jobs where kind='policy_recheck'"
        assert {b for b, _, _ in rows} <= {b for (b,) in _rows(conn, rechecks)}
        # Changing only the model marker invalidates the cached version.
        _rows(
            ml,
            "update ml.bill_embeddings set model_version='old' where bill_id=%s returning 1",
            (center,),
        )
        embeddings.process(ml, store, model, center)
        assert model.calls == calls + 1
        # A newer version out of range drops all former matches.
        store.put("text/new.txt", b"replacement 10", "text/plain")
        _rows(
            conn,
            """insert into core.bill_versions
                (bill_id, source_version_key, version_label, ordinal, url, text_object_key)
                values (%s, 'v2', 'Substitute', 2, 'https://example.test/new', 'text/new.txt')
                returning id""",
            (center,),
        )
        embeddings.process(ml, store, model, center)
        assert _rows(ml, sql, (center,)) == []

        far = _add_bill(conn, store, WA_ID, session, 6300, "unrelated -10")
        with closing(
            pg8000.dbapi.connect(host=HOST, database=scratch_db, user="kestrel", password="kestrel")
        ) as admin:
            counts = """select (select count(*) from core.bill_events),
                               (select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end)"""  # noqa: E501
            before = _rows(admin, counts)
            assert backfill.due_extras(conn, "embed", WA_ID, 1) == [far]
            assert backfill.queue_extras(conn, "embed", [far, far]) == 1
            assert _rows(
                conn, "select priority from ingest.jobs where dedupe_key=%s", ("embed_bill:" + far,)
            ) == [(backfill.PRIORITY,)]
            embeddings.process(ml, store, model, far)
            assert _rows(ml, sql, (far,)) == []
            assert _rows(admin, counts) == before


def test_backfill_priority_skips_recheck_fanout(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    """Backfill-priority embed_bill jobs (priority >= 8) skip neighbor policy_recheck fan-out."""
    _fetched(conn, store, None)
    [(session,)] = _rows(conn, "select session_id::text from core.bills where base_number=1128")
    b1 = _add_bill(conn, store, WA_ID, session, 6401, "alpha 0.01")
    b2 = _add_bill(conn, store, WA_ID, session, 6402, "beta 0.02")
    model = Fake()
    with closing(
        pg8000.dbapi.connect(
            host=HOST, database=scratch_db, user="kestrel_ml", password="kestrel_ml"
        )
    ) as ml:
        embeddings.process(ml, store, model, b1, priority=backfill.PRIORITY)
        embeddings.process(ml, store, model, b2, priority=backfill.PRIORITY)
    assert _rows(conn, "select count(*) from ingest.jobs where kind='policy_recheck'") == [(0,)]


def test_backfill_embed_only_and_auto_queue_matches(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    """embed_only leaves matched_at null; auto_queue_matches_if_drained waits until embed_bill
    is empty, queues policy_recheck, and never re-queues zero-match bills after matching
    (K-864, K-865, decisions 0774 and 0775)."""
    _fetched(conn, store, None)
    [(session,)] = _rows(conn, "select session_id::text from core.bills where base_number=1128")
    b1 = _add_bill(conn, store, WA_ID, session, 6501, "alpha 0.01")
    b2 = _add_bill(conn, store, WA_ID, session, 6502, "beta 0.02")
    far = _add_bill(conn, store, WA_ID, session, 6503, "unrelated -10")
    model = Fake()
    with closing(
        pg8000.dbapi.connect(
            host=HOST, database=scratch_db, user="kestrel_ml", password="kestrel_ml"
        )
    ) as ml:
        embeddings.process(ml, store, model, b1, priority=backfill.PRIORITY, embed_only=True)
        embeddings.process(ml, store, model, b2, priority=backfill.PRIORITY, embed_only=True)
        embeddings.process(ml, store, model, far, priority=backfill.PRIORITY, embed_only=True)
        assert _rows(ml, "select count(*) from ml.bill_embeddings where matched_at is null") == [
            (3,)
        ]
        assert _rows(ml, "select count(*) from ml.policy_matches") == [(0,)]
        # While an embed_bill job is still pending (_fetched queued one), auto-queue waits.
        assert embeddings.auto_queue_matches_if_drained(ml, limit=10) == 0
        _rows(
            conn,
            "update ingest.jobs set status='done' where kind='embed_bill' returning id",
        )
        # Once embed_bill is drained, auto-queue queues all 3 unmatched bills.
        assert embeddings.auto_queue_matches_if_drained(ml, limit=10) == 3
        # Idempotent while policy_recheck jobs are pending.
        assert embeddings.auto_queue_matches_if_drained(ml, limit=10) == 0
        # Run policy_recheck on b1 (has match) and far (zero matches).
        embeddings.process(ml, store, model, b1, recheck=True, priority=backfill.PRIORITY)
        embeddings.process(ml, store, model, far, recheck=True, priority=backfill.PRIORITY)
        assert _rows(ml, "select count(*) from ml.policy_matches where bill_id=%s", (b1,)) == [(1,)]
        assert _rows(ml, "select count(*) from ml.policy_matches where bill_id=%s", (far,)) == [
            (0,)
        ]
        # Even after policy_recheck jobs are marked done, matched_at prevents re-queuing far.
        _rows(
            conn,
            "update ingest.jobs set status='done' where kind='policy_recheck' returning id",
        )
        # Only b2 still has matched_at is null.
        assert embeddings.auto_queue_matches_if_drained(ml, limit=10) == 1


def test_evaluation() -> None:
    from scripts.evaluate_policy import FIXTURE, load, metrics

    docs, pairs = load(FIXTURE)
    assert 10 <= len(pairs) <= 20
    assert {label for _, _, label in pairs} == {True, False}
    assert all(docs[a][1] and docs[b][1] for a, b, _ in pairs)
    assert metrics([(True, True), (False, True), (True, False)]) == (0.5, 0.5)
