"""K-498: Arizona's past sessions get their versions and JLBC notes from BillInfo (decision 0549).

The bills are written first as Open States writes them: lower-case `legtext` paths, and here
without each bill's last version, which the backfill must add. The answers are the recorded
`BillInfo` ones (`fixtures/az_legservice`, session 130). No test calls the service: `ReplaySoap`
fails on any call it was not given (rule 14).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from kestrel_ingest.adapters.az_legservice import endpoints, past
from kestrel_ingest.adapters.az_legservice.live import ensure_az
from kestrel_ingest.adapters.az_legservice.parse import AZ, TZ
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.host_moves import canonical_url
from kestrel_ingest.pipeline.precedence import doc_name
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.snapshot import VersionSnap

from fast.kit import count
from fast.test_k488_az_db import BILLS, FIX, SESSION, SID, ReplaySoap
from fast.test_k496_az_documents import snapshot

NOW = datetime(2026, 12, 5, 18, 0, tzinfo=UTC)  # the runner follows 58th-1st-regular


def soap() -> ReplaySoap:
    return ReplaySoap(
        {
            endpoints.call_url(endpoints.BILL_INFO, {"SessionID": SID, "BillNum": b}): (
                FIX / f"BillInfo-130-{b}.xml"
            ).read_bytes()
            for b in BILLS
        }
    )


def az_versions() -> dict[str, list[VersionSnap]]:
    return {b: list(snapshot(b).versions) for b in BILLS}


def seed_open_states(conn: Any) -> None:
    """Each bill as Open States wrote it: its versions but the last, at lower-case paths, and
    no fiscal note. Their text jobs are done, as in production."""
    ensure_az(conn, SESSION)
    for bill in BILLS:
        az = snapshot(bill)
        versions = tuple(
            VersionSnap(
                source_version_key=f"{v.version_label}|{i}",
                version_label=v.version_label,
                url=canonical_url(v.url),
                media_type=v.media_type,
            )
            for i, v in enumerate(az.versions[:-1])
        )
        os = az.model_copy(
            update={
                "source": "openstates",
                "source_key": f"ocd-bill/az-{bill.lower()}",
                "versions": versions,
                "fiscal_links": (),
            }
        )
        run_id = start_run(conn, "openstates", AZ, "backfill")
        cur = conn.cursor()
        cur.execute(
            "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
            " values (%s, 'openstates', %s, 1, %s, %s) returning id",
            (run_id, f"https://example.test/{bill}", b"\x00" * 32, f"os/{bill}"),
        )
        raw_id = int(cur.fetchone()[0])
        conn.commit()
        commit_snapshot(
            conn, os, run_id=run_id, run_kind="backfill", raw_object_id=raw_id, timezone=TZ
        )
    cur = conn.cursor()
    cur.execute("update ingest.jobs set status = 'done' where kind = 'fetch_text'")
    conn.commit()


def live_versions(conn: Any) -> dict[str, list[str]]:
    cur = conn.cursor()
    cur.execute(
        "select b.bill_type || b.base_number, v.url from core.bill_versions v"
        " join core.bills b on b.id = v.bill_id where v.removed_at is null order by v.ordinal"
    )
    out: dict[str, list[str]] = {}
    for name, url in cur.fetchall():
        out.setdefault(str(name), []).append(str(url))
    conn.commit()
    return out


def pending_text_jobs(conn: Any) -> int:
    return count(
        conn, "select count(*) from ingest.jobs where kind = 'fetch_text' and status = 'pending'"
    )


def test_a_dry_run_calls_nothing_and_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed_open_states(conn)
    before = live_versions(conn)
    runs = count(conn, "select count(*) from ingest.runs")
    replay = soap()
    result = past.run_past(conn, replay, store, dry_run=True, now=NOW)
    assert result.status == "dry_run" and not result.errors
    assert replay.calls == []
    assert result.counts["bills"] == len(BILLS) and result.counts["calls_due"] == len(BILLS)
    assert live_versions(conn) == before
    assert count(conn, "select count(*) from ingest.runs") == runs


def test_the_backfill_adds_what_open_states_lacks_quietly(conn: Any, store: LocalRawStore) -> None:
    seed_open_states(conn)
    events = count(conn, "select count(*) from core.bill_events")
    replay = soap()
    result = past.run_past(conn, replay, store, now=NOW)
    assert result.status == "succeeded", result.errors
    assert len(replay.calls) == len(BILLS) and result.counts["calls"] == len(BILLS)
    expected = az_versions()
    with_versions = [b for b in BILLS if expected[b]]
    assert result.counts["versions_added"] == len(with_versions)
    assert result.counts["versions_known"] == sum(len(expected[b]) - 1 for b in with_versions)
    got = live_versions(conn)
    for bill in with_versions:
        # One row per document: Open States' lower-case rows kept, the last one added as named.
        assert sorted(doc_name(u) for u in got[bill]) == sorted(
            doc_name(v.url) for v in expected[bill]
        )
        assert set(got[bill]) == {canonical_url(v.url) for v in expected[bill][:-1]} | {
            expected[bill][-1].url
        }
    # HB 2001, HCR 2001 and HR 2001 share a number; each has only its own documents.
    for bill in ("HB2001", "HCR2001", "HR2001"):
        assert all(bill.lower() in u.lower() for u in got.get(bill, []))
    # SB 1216's JLBC note, link-only.
    assert [
        tuple(r)
        for r in _rows(
            conn, "select source, source_key, parse_status from core.fiscal_note_packages"
        )
    ] == [("az-jlbc", "57th-2nd-regular/sb1216.docx", "link_only")]
    # A backfill: no events; the new versions' text jobs wait behind live work.
    assert count(conn, "select count(*) from core.bill_events") == events
    assert pending_text_jobs(conn) == len(with_versions)
    assert (
        count(conn, "select count(*) from ingest.raw_objects where source = 'az-legservice'") == 8
    )


def _rows(conn: Any, sql: str) -> list[Any]:
    cur = conn.cursor()
    cur.execute(sql)
    rows = cur.fetchall()
    conn.commit()
    return list(rows)


def test_a_second_run_calls_nothing_and_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed_open_states(conn)
    past.run_past(conn, soap(), store, now=NOW)
    before = live_versions(conn)
    replay = soap()
    again = past.run_past(conn, replay, store, now=NOW)
    assert again.status == "succeeded", again.errors
    assert replay.calls == [] and again.counts["answers_stored"] == len(BILLS)
    assert again.counts["versions_added"] == 0 and again.counts["notes_written"] == 0
    assert live_versions(conn) == before


def test_a_limited_run_stops_and_the_next_goes_on(conn: Any, store: LocalRawStore) -> None:
    seed_open_states(conn)
    first = soap()
    result = past.run_past(conn, first, store, limit=3, now=NOW)
    assert len(first.calls) == 3 and result.counts["calls_due"] == len(BILLS) - 3
    rest = soap()
    result = past.run_past(conn, rest, store, now=NOW)
    assert len(rest.calls) == len(BILLS) - 3
    assert set(first.calls).isdisjoint(rest.calls)


def test_the_session_the_runner_follows_is_left_out(conn: Any, store: LocalRawStore) -> None:
    seed_open_states(conn)
    assert past.past_sessions(conn, store, NOW.date()) == [SESSION]
    # In June 2026 the runner follows the 57th Legislature's second session itself.
    assert past.past_sessions(conn, store, datetime(2026, 6, 1).date()) == []


def test_without_credentials_the_backfill_is_skipped(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(endpoints, "credentials", lambda: None)
    assert past.main([]) == 0
    assert "skipped: no credentials" in capsys.readouterr().out
