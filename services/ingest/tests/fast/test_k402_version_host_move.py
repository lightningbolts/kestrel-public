"""K-402: a version whose URL changed only because its host moved keeps its text (decision 0460).

Alabama moved its files from alison.legislature.state.al.us to alaleg.gov (decision 0459). A
stored version on the old host, read again on the new one, is the same document: one row, its
URL updated, its text and summary kept, no `version.added`, no text job. Any other URL change is
a new document, as before (decision 0057). The bills come from the real K-400 fixtures
(`FakeAlison`); the old-host rows are made here. No test calls the live source.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from kestrel_ingest.adapters.al_alison.parse import AL, SOURCE, TZ
from kestrel_ingest.pipeline.commit import CommitResult, commit_snapshot
from kestrel_ingest.pipeline.host_moves import HOST_MOVES, canonical_url, old_urls, same_document
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import RunKind, start_run
from kestrel_ingest.snapshot import BillSnapshot, VersionSnap

from fast.kit import assert_changes, count
from fast.test_k120_al_alison_db import WEDNESDAY, backfill, central, run

OLD = "https://alison.legislature.state.al.us/"
NEW = "https://alaleg.gov/"
PATH = "files/pdf/SearchableInstruments/2026SS1/HB9001-int.pdf"


# --- the table -----------------------------------------------------------------------------------


def test_the_table_names_alabama() -> None:
    assert HOST_MOVES == {"alison.legislature.state.al.us": "alaleg.gov"}


@pytest.mark.parametrize(
    "old,new,same",
    [
        (OLD + PATH, NEW + PATH, True),
        (NEW + PATH, NEW + PATH, True),
        (OLD + PATH, OLD + PATH, True),
        ("https://ALISON.legislature.state.al.us/" + PATH, NEW + PATH, True),
        (OLD + PATH + "?v=1", NEW + PATH + "?v=1", True),
        (OLD + PATH, NEW + PATH.replace("int", "eng"), False),  # another path
        (OLD + PATH + "?v=1", NEW + PATH + "?v=2", False),  # another query
        (OLD + PATH, NEW + PATH.upper(), False),  # paths are case-sensitive
        ("http://alison.legislature.state.al.us/" + PATH, NEW + PATH, False),  # another scheme
        (OLD + PATH, "https://alaleg.gov:8443/" + PATH, False),  # another port
        ("https://old.example.gov/" + PATH, "https://new.example.gov/" + PATH, False),  # unlisted
        ("https://alaleg.gov.evil.test/" + PATH, NEW + PATH, False),
        ("not a url", "not a url", True),
        ("not a url", NEW + PATH, False),
    ],
)
def test_same_document(old: str, new: str, same: bool) -> None:
    assert same_document(old, new) is same
    assert same_document(new, old) is same


def test_old_urls_and_canonical() -> None:
    assert canonical_url(OLD + PATH) == NEW + PATH
    assert canonical_url(NEW + PATH) == NEW + PATH
    assert canonical_url("https://example.gov/x") == "https://example.gov/x"
    assert old_urls(NEW + PATH) == [NEW + PATH, OLD + PATH]
    assert old_urls("https://example.gov/x") == ["https://example.gov/x"]


# --- the real fixtures ---------------------------------------------------------------------------


def _rows(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def _to_old_host(conn: Any) -> list[tuple[Any, str]]:
    """Put every stored Alabama version on the old host, as production held them before
    K-400, and give each a text, a diff-free summary and its lengths, as if read."""
    cur = conn.cursor()
    cur.execute(
        "update core.bill_versions v set url = replace(v.url, %s, %s),"
        " text_sha256 = decode('aa', 'hex'), text_object_key = 'text/aa', page_count = 1"
        " from core.bills b where b.id = v.bill_id and b.jurisdiction_id = %s"
        " and v.url like %s returning v.id, v.url",
        (NEW, OLD, AL, NEW + "%"),
    )
    moved = [(r[0], str(r[1])) for r in cur.fetchall()]
    for vid, _ in moved:
        cur.execute(
            "insert into core.summaries (version_id, style, prompt_version, model, body)"
            " values (%s, 'plain', 'p1', 'm', 'Kept.')",
            (vid,),
        )
        cur.execute(
            "insert into core.summary_lengths (version_id, prompt_version, model, one_sentence,"
            " input_chars, text_chars) values (%s, 'k61-v1', 'm', 'Kept.', 1, 1)",
            (vid,),
        )
    cur.execute("update ingest.jobs set status = 'done' where kind = 'fetch_text'")
    conn.commit()
    return moved


def _pending_text_jobs(conn: Any) -> int:
    return count(
        conn, "select count(*) from ingest.jobs where kind = 'fetch_text' and status = 'pending'"
    )


def test_a_poll_on_the_new_host_keeps_every_old_host_version(
    conn: Any, store: LocalRawStore
) -> None:
    """The production case: versions stored on the old host, the bills read again on the new.
    The Wednesday poll writes exactly its own events, and no `version.added`."""
    backfill(conn, store)
    moved = _to_old_host(conn)
    assert moved, "the fixtures hold versions"
    result, _ = run(conn, store, date(2026, 5, 6), central(6, 21))
    assert_changes(conn, result, WEDNESDAY)
    rows = {
        r[0]: r[1:]
        for r in _rows(
            conn,
            "select v.id, v.url, v.text_sha256 is not null,"
            " (select count(*) from core.summaries s where s.version_id = v.id),"
            " (select count(*) from core.summary_lengths l where l.version_id = v.id)"
            " from core.bill_versions v join core.bills b on b.id = v.bill_id"
            " where b.jurisdiction_id = %s and v.removed_at is null",
            AL,
        )
    }
    assert set(rows) == {vid for vid, _ in moved}  # no second row for any document
    rewritten = [vid for vid, url in moved if rows[vid][0] != url]
    assert rewritten, "the poll read some of these bills again"
    for vid, url in moved:
        new_url, has_text, summaries, lengths = rows[vid]
        assert new_url in (url, url.replace(OLD, NEW))
        assert has_text and summaries == 1 and lengths == 1
    for vid in rewritten:
        assert rows[vid][0].startswith(NEW)
    assert _pending_text_jobs(conn) == 0


# --- one bill, committed directly ----------------------------------------------------------------


def _snap(*versions: VersionSnap, title: str = "Relating to state files.") -> BillSnapshot:
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{SOURCE}/2026SS1/HB 9001",
        jurisdiction_id=AL,
        session_identifier="2026s1",
        bill_type="HB",
        base_number=9001,
        identifier="HB 9001",
        origin_chamber_id="al-lower",
        title=title,
        introduced_on=date(2026, 5, 1),
        versions=versions,
    )


def _version(url: str, key: str = "Introduced|2026-05-01") -> VersionSnap:
    return VersionSnap(
        source_version_key=key,
        version_label="Introduced",
        version_date=date(2026, 5, 1),
        url=url,
        media_type="application/pdf",
    )


def _commit(conn: Any, snap: BillSnapshot, kind: RunKind = "live") -> CommitResult:
    run_id = start_run(conn, SOURCE, AL, kind)
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
        " values (%s, %s, %s, 1, %s, %s) returning id",
        (run_id, SOURCE, NEW + "graphql", b"\x00" * 32, f"{SOURCE}/x/{run_id}"),
    )
    raw_id = int(cur.fetchone()[0])
    conn.commit()
    return commit_snapshot(
        conn, snap, run_id=run_id, run_kind=kind, raw_object_id=raw_id, timezone=TZ
    )


def _stored(conn: Any) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select v.id, v.url, v.text_sha256 is not null,"
        " (select count(*) from core.summaries s where s.version_id = v.id)"
        " from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.jurisdiction_id = %s and b.base_number = 9001 and v.removed_at is null"
        " order by v.ordinal",
        AL,
    )


def _stored_on(conn: Any, store: LocalRawStore, url: str) -> Any:
    """The bill with one version at `url`, read, summarized, its text job done."""
    backfill(conn, store)  # the session and the real bills
    _commit(conn, _snap(_version(url)), "backfill")
    ((vid, _, _, _),) = _stored(conn)
    cur = conn.cursor()
    cur.execute(
        "update core.bill_versions set text_sha256 = decode('aa', 'hex'),"
        " text_object_key = 'text/aa', page_count = 1 where id = %s",
        (vid,),
    )
    cur.execute(
        "insert into core.summaries (version_id, style, prompt_version, model, body)"
        " values (%s, 'plain', 'p1', 'm', 'Kept.')",
        (vid,),
    )
    cur.execute("update ingest.jobs set status = 'done' where kind = 'fetch_text'")
    conn.commit()
    return vid


def _version_events(done: CommitResult) -> list[tuple[str, str]]:
    return [(e.type, e.dedupe_key) for e in done.events if e.type == "version.added"]


@pytest.mark.parametrize("kind", ["live", "backfill"])
def test_only_the_host_moved(conn: Any, store: LocalRawStore, kind: RunKind) -> None:
    vid = _stored_on(conn, store, OLD + PATH)
    done = _commit(conn, _snap(_version(NEW + PATH)), kind)
    assert done.changed
    assert _stored(conn) == [(vid, NEW + PATH, True, 1)]  # one row, URL updated, text kept
    assert _version_events(done) == []
    assert done.events == []
    assert _pending_text_jobs(conn) == 0
    # The same payload again writes nothing (idempotency).
    again = _commit(conn, _snap(_version(NEW + PATH)), kind)
    assert not again.changed and again.events == []
    assert _stored(conn) == [(vid, NEW + PATH, True, 1)]


def test_a_key_change_with_a_host_move_keeps_the_row(conn: Any, store: LocalRawStore) -> None:
    """The match finds the moved document under a new key too (decision 0057's same-URL rule)."""
    vid = _stored_on(conn, store, OLD + PATH)
    done = _commit(conn, _snap(_version(NEW + PATH, key="Introduced|2026-05-01|x")))
    assert _stored(conn) == [(vid, NEW + PATH, True, 1)]
    assert _version_events(done) == []
    assert _pending_text_jobs(conn) == 0


@pytest.mark.parametrize("kind", ["live", "backfill"])
def test_another_path_on_the_new_host_is_a_new_document(
    conn: Any, store: LocalRawStore, kind: RunKind
) -> None:
    vid = _stored_on(conn, store, OLD + PATH)
    other = NEW + PATH.replace("-int", "-eng")
    done = _commit(conn, _snap(_version(other)), kind)
    assert _stored(conn) == [(vid, other, False, 0)]  # same row, text and summary cleared
    if kind == "live":
        assert _version_events(done) == [("version.added", other)]
    else:
        assert done.events == []  # rule 5
    assert _pending_text_jobs(conn) == 1


def test_a_host_not_in_the_table_is_a_new_document(conn: Any, store: LocalRawStore) -> None:
    before = "https://files.example.gov/" + PATH
    after = "https://docs.example.gov/" + PATH
    vid = _stored_on(conn, store, before)
    done = _commit(conn, _snap(_version(after)))
    assert _stored(conn) == [(vid, after, False, 0)]
    assert _version_events(done) == [("version.added", after)]
    assert _pending_text_jobs(conn) == 1


def test_a_new_version_beside_a_moved_one(conn: Any, store: LocalRawStore) -> None:
    """The moved document stays quiet; the bill's genuinely new version is announced."""
    vid = _stored_on(conn, store, OLD + PATH)
    eng = NEW + PATH.replace("-int", "-eng")
    done = _commit(
        conn,
        _snap(_version(NEW + PATH), _version(eng, key="Engrossed|2026-05-05")),
    )
    rows = sorted(_stored(conn), key=lambda r: r[1])
    assert rows[1] == (vid, NEW + PATH, True, 1)  # kept
    assert rows[0][1:] == (eng, False, 0)  # added
    assert _version_events(done) == [("version.added", eng)]
    assert _pending_text_jobs(conn) == 1
    assert count(conn, "select count(*) from core.bills where base_number = 9001") == 1


# --- the primary takes over a secondary's version on the old host ---------------------------------


def test_the_primary_takes_over_a_version_whose_host_moved(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Washington's fast adapter takes over an Open States version at the same URL (decision
    0014). A URL whose host alone moved is the same URL: one row, its text kept, no event. The
    table holds no Washington host, so this test adds one for itself."""
    from kestrel_ingest.identity import WA
    from kestrel_ingest.pipeline.reference import ensure_wa

    monkeypatch.setitem(HOST_MOVES, "old-lawfiles.example.test", "lawfilesext.leg.wa.gov")
    path = "biennium/2025-26/Pdf/Bills/House%20Bills/1000.pdf"
    ensure_wa(conn, "2025-2026")

    def snap(source: str, url: str) -> BillSnapshot:
        return BillSnapshot(
            source=source,
            source_key=f"{source}/2025-2026/HB 1000",
            jurisdiction_id=WA,
            session_identifier="2025-2026",
            bill_type="HB",
            base_number=1000,
            identifier="HB 1000",
            origin_chamber_id="wa-lower",
            title="Concerning records.",
            introduced_on=date(2025, 1, 13),
            versions=(
                VersionSnap(
                    source_version_key="Original Bill|2025-01-13",
                    version_label="Original Bill",
                    version_date=date(2025, 1, 13),
                    url=url,
                    media_type="application/pdf",
                ),
            ),
        )

    def commit(s: BillSnapshot) -> CommitResult:
        run_id = start_run(conn, s.source, WA, "live")
        cur = conn.cursor()
        cur.execute(
            "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
            " values (%s, %s, %s, 1, %s, %s) returning id",
            (run_id, s.source, "https://example.test/x", b"\x00" * 32, f"{s.source}/{run_id}"),
        )
        raw_id = int(cur.fetchone()[0])
        conn.commit()
        return commit_snapshot(
            conn,
            s,
            run_id=run_id,
            run_kind="live",
            raw_object_id=raw_id,
            timezone="America/Los_Angeles",
        )

    commit(snap("openstates", "https://old-lawfiles.example.test/" + path))
    cur = conn.cursor()
    cur.execute("update core.bill_versions set text_sha256 = decode('aa', 'hex') returning id")
    (vid,) = cur.fetchone()
    cur.execute("update ingest.jobs set status = 'done' where kind = 'fetch_text'")
    conn.commit()

    new = "https://lawfilesext.leg.wa.gov/" + path
    done = commit(snap("wa-wslws", new))
    assert _version_events(done) == []
    assert _rows(
        conn,
        "select id, url, text_sha256 is not null from core.bill_versions where removed_at is null",
    ) == [(vid, new, True)]
    assert _pending_text_jobs(conn) == 0
