"""Tests for K-577 (decision 0613): faster statute fetching, batch writes, incremental
cross-references, and per-host approved rates."""

from __future__ import annotations

import io
import json
import os
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest import http
from kestrel_ingest.backfill.rawstore import DirStore, RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state, ensure_us
from kestrel_ingest.statutes import store, us_code, wa_rcw
from kestrel_ingest.statutes.__main__ import (
    US,
    WA,
    StatuteLoader,
    load_rcw,
    load_us_code,
)

RCW_FIXTURES = Path(__file__).parent / "fixtures" / "k168_rcw"
RCW_MANIFEST: dict[str, str] = json.loads((RCW_FIXTURES / "manifest.json").read_text())
US_FIXTURES = Path(__file__).parent / "fixtures" / "k561_us_code"
US_INDEX = US_FIXTURES / "download-119-149.html"
ZIP = US_FIXTURES / "xml_usc01@119-149.zip"
_, _US_TITLES = us_code.parse_index(US_INDEX.read_bytes(), us_code.ROOT)
TITLE_1 = _US_TITLES[0]


def changed_title_1() -> bytes:
    with zipfile.ZipFile(io.BytesIO(ZIP.read_bytes())) as archive:
        xml = archive.read("usc01.xml")
    old = b"In determining the meaning of any Act of Congress"
    new = b"In determining the meaning of any Act of Congress, as amended by this section"
    assert old in xml
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("usc01.xml", xml.replace(old, new, 1))
    return out.getvalue()


def test_statute_hosts_stay_at_one_request_a_second(monkeypatch: pytest.MonkeyPatch) -> None:
    """No host-approved rate yet (decision 0613): both statute hosts get the default pacing, a
    robots.txt Crawl-delay still wins, and KESTREL_HOST_RATES can never raise them."""
    monkeypatch.delenv("KESTREL_HOST_RATES", raising=False)
    client = http.PoliteClient("Kestrel/test")
    assert "lawfilesext.leg.wa.gov" not in http.HOST_RATES
    assert "uscode.house.gov" not in http.HOST_RATES
    assert client.interval("lawfilesext.leg.wa.gov") == pytest.approx(1.0)
    assert client.interval("uscode.house.gov") == pytest.approx(1.0)
    client._intervals["lawfilesext.leg.wa.gov"] = 2.0
    assert client.interval("lawfilesext.leg.wa.gov") == 2.0
    raised = http.host_rates({"KESTREL_HOST_RATES": "lawfilesext.leg.wa.gov=50"})
    assert "lawfilesext.leg.wa.gov" not in raised


@dataclass(frozen=True)
class _FakeResp:
    url: str
    status: int
    media_type: str | None
    body: bytes


class _FakeClient:
    def __init__(
        self,
        payloads: dict[str, bytes],
        fail: set[str] | None = None,
        statuses: dict[str, int] | None = None,
    ) -> None:
        self.payloads = payloads
        self.fail = fail or set()
        self.statuses = statuses or {}
        self.calls: list[str] = []

    def get(self, url: str) -> _FakeResp:
        self.calls.append(url)
        if url in self.fail:
            raise RuntimeError("boom")
        return _FakeResp(url, self.statuses.get(url, 200), "text/html", self.payloads[url])


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    c.autocommit = False
    yield c
    c.rollback()
    c.close()


def test_batch_nodes_statutes_and_incremental_references(conn: Any) -> None:
    ensure_state(conn, "wa")
    run = Run(conn, wa_rcw.ADAPTER, "live", WA)
    n1 = wa_rcw.Node("section", "RCW 99.1.010", "RCW 99.1", "0099.1.010")
    n2 = wa_rcw.Node("section", "RCW 99.1.020", "RCW 99.1", "0099.1.020")
    s1 = wa_rcw.Section(
        cite="RCW 99.1.010",
        title="First",
        body="See RCW 99.1.020 for definitions.",
        history=None,
        notes=None,
    )
    s2 = wa_rcw.Section(
        cite="RCW 99.1.020",
        title="Second",
        body="No external citations here.",
        history=None,
        notes=None,
    )

    n_counts = store.upsert_nodes_batch(
        conn,
        WA,
        [
            (n1, "First", "https://example.test/1", "s1", 2),
            (n2, "Second", "https://example.test/2", "s1", 2),
        ],
        run.id,
    )
    assert n_counts == {"added": 2, "changed": 0, "unchanged": 0}

    s_counts, touched = store.record_statutes_batch(
        conn,
        WA,
        [(s1, "https://example.test/1", None), (s2, "https://example.test/2", None)],
        run.id,
    )
    assert s_counts == {"added": 2, "changed": 0, "unchanged": 0}
    assert touched == {"RCW 99.1.010", "RCW 99.1.020"}

    # Identical batch writes nothing (rule 4).
    assert store.upsert_nodes_batch(
        conn,
        WA,
        [
            (n1, "First", "https://example.test/1", "s1", 2),
            (n2, "Second", "https://example.test/2", "s1", 2),
        ],
        run.id,
    ) == {"added": 0, "changed": 0, "unchanged": 2}
    s_counts2, touched2 = store.record_statutes_batch(
        conn,
        WA,
        [(s1, "https://example.test/1", None), (s2, "https://example.test/2", None)],
        run.id,
    )
    assert s_counts2 == {"added": 0, "changed": 0, "unchanged": 2}
    assert touched2 == set()

    # Incremental refresh on touched cites populates references; empty set is a no-op.
    assert store.refresh_references(conn, WA, cites=touched) == {
        "references_added": 1,
        "references_deleted": 0,
    }
    assert store.refresh_references(conn, WA, cites=set()) == {
        "references_added": 0,
        "references_deleted": 0,
    }

    # Updating only s2 adds its new reference without touching s1's reference.
    s2_updated = wa_rcw.Section(
        cite="RCW 99.1.020",
        title="Second",
        body="Cross-references RCW 99.1.010 now.",
        history=None,
        notes=None,
    )
    s_counts3, touched3 = store.record_statutes_batch(
        conn,
        WA,
        [(s1, "https://example.test/1", None), (s2_updated, "https://example.test/2", None)],
        run.id,
    )
    assert s_counts3 == {"added": 0, "changed": 1, "unchanged": 1}
    assert touched3 == {"RCW 99.1.020"}
    assert store.refresh_references(conn, WA, cites=touched3) == {
        "references_added": 1,
        "references_deleted": 0,
    }
    cur = conn.cursor()
    cur.execute(
        "select from_cite, to_cite from core.statute_references"
        " where jurisdiction_id = %s and from_cite in ('RCW 99.1.010', 'RCW 99.1.020')"
        " order by from_cite, to_cite",
        (WA,),
    )
    assert [tuple(r) for r in cur.fetchall()] == [
        ("RCW 99.1.010", "RCW 99.1.020"),
        ("RCW 99.1.020", "RCW 99.1.010"),
    ]


def test_statute_loader_batch_and_prefetch_store_raw_first(conn: Any, tmp_path: Path) -> None:
    ensure_state(conn, "wa")
    run = Run(conn, wa_rcw.ADAPTER, "live", WA)
    raw_store = DirStore(tmp_path)
    urls = ["https://example.test/a", "https://example.test/b", "https://example.test/bad"]
    client = _FakeClient(
        {"https://example.test/a": b"alpha", "https://example.test/b": b"beta"},
        fail={"https://example.test/bad"},
    )
    # Prevent StatuteLoader from committing the test transaction.
    real_commit = conn.commit
    conn.commit = lambda: None
    try:
        loader = StatuteLoader(conn, raw_store, run, wa_rcw.ADAPTER, client)
        got = loader.get_many(urls, workers=2)
        assert got["https://example.test/a"] is not None
        assert got["https://example.test/a"].payload == b"alpha"
        assert got["https://example.test/b"] is not None
        assert got["https://example.test/b"].payload == b"beta"
        assert got["https://example.test/bad"] is None
        assert len(run.errors) == 1

        # Verify iter_prefetched yields in order and records raw_objects before yielding.
        streamed = list(
            loader.iter_prefetched(["https://example.test/a", "https://example.test/b"], workers=2)
        )
        assert [u for u, _ in streamed] == ["https://example.test/a", "https://example.test/b"]
        assert all(raw is not None and raw.id > 0 for _, raw in streamed)
    finally:
        conn.commit = real_commit


def test_an_error_answer_is_a_failed_fetch_not_a_payload(conn: Any, tmp_path: Path) -> None:
    """PoliteClient returns 4xx and 5xx answers instead of raising: an error page must never be
    stored or parsed as a statute, on any of the three fetch paths."""
    ensure_state(conn, "wa")
    run = Run(conn, wa_rcw.ADAPTER, "live", WA)
    ok, busy, gone = (f"https://example.test/{n}" for n in ("ok", "busy", "gone"))
    client = _FakeClient(
        {ok: b"alpha", busy: b"<h1>Service Unavailable</h1>", gone: b"<h1>Not Found</h1>"},
        statuses={busy: 503, gone: 404},
    )
    real_commit = conn.commit
    conn.commit = lambda: None
    try:
        loader = StatuteLoader(conn, DirStore(tmp_path), run, wa_rcw.ADAPTER, client)
        assert loader.get(busy) is None
        got = loader.get_many([ok, busy, gone], workers=2)
        assert got[ok] is not None and got[busy] is None and got[gone] is None
        streamed = dict(loader.iter_prefetched([busy, ok], workers=2))
        assert streamed[busy] is None and streamed[ok] is not None
        assert len(run.errors) == 4
        cur = conn.cursor()
        cur.execute(
            "select count(*) from ingest.raw_objects where run_id = %s and url = any(%s)",
            (run.id, [busy, gone]),
        )
        assert cur.fetchone()[0] == 0
    finally:
        conn.commit = real_commit


def test_pipelined_rcw_and_us_code_loaders(conn: Any, tmp_path: Path) -> None:
    # End-to-end WA RCW via StatuteLoader.get_many
    ensure_state(conn, "wa")
    rcw_payloads = {url: (RCW_FIXTURES / name).read_bytes() for name, url in RCW_MANIFEST.items()}
    run_wa = Run(conn, wa_rcw.ADAPTER, "live", WA)
    raw_store = DirStore(tmp_path)
    real_commit = conn.commit
    conn.commit = lambda: None
    try:
        loader_wa = StatuteLoader(
            conn, raw_store, run_wa, wa_rcw.ADAPTER, _FakeClient(rcw_payloads)
        )
        load_rcw(conn, run_wa, loader_wa.get, get_many=loader_wa.get_many, titles={"49"})
        assert run_wa.counts["statutes_added"] > 0
        assert run_wa.counts["nodes_added"] > 0

        # End-to-end U.S. Code via StatuteLoader.iter_prefetched
        ensure_us(conn)
        us_payloads = {
            us_code.ROOT: US_INDEX.read_bytes(),
            TITLE_1.url: ZIP.read_bytes(),
        }
        run_us = Run(conn, us_code.ADAPTER, "live", US)
        loader_us = StatuteLoader(
            conn, raw_store, run_us, us_code.ADAPTER, _FakeClient(us_payloads)
        )
        load_us_code(
            conn,
            run_us,
            loader_us.get,
            iter_prefetched=loader_us.iter_prefetched,
            titles={"1"},
        )
        assert run_us.counts["titles_read"] == 1
        assert run_us.counts["statutes_added"] == 39

        # Re-read with one changed section via --force: only 1 statute changes.
        us_payloads[TITLE_1.url] = changed_title_1()
        run_us2 = Run(conn, us_code.ADAPTER, "live", US)
        loader_us2 = StatuteLoader(
            conn, raw_store, run_us2, us_code.ADAPTER, _FakeClient(us_payloads)
        )
        load_us_code(
            conn,
            run_us2,
            loader_us2.get,
            iter_prefetched=loader_us2.iter_prefetched,
            titles={"1"},
            force=True,
        )
        assert run_us2.counts["statutes_changed"] == 1
        assert run_us2.counts["statutes_unchanged"] == 38
    finally:
        conn.commit = real_commit


PUBLISH_XML = (RCW_FIXTURES / "RcwPublishInfo.xml").read_bytes()


def test_publish_info_parses_the_currency_date() -> None:
    assert wa_rcw.parse_publish_date(PUBLISH_XML) == 20261204
    assert wa_rcw.parse_publish_date(b"<SearchBase></SearchBase>") is None
    assert wa_rcw.parse_publish_date(b"not xml") is None


class _PublishOnly:
    """A get that serves only the publish info, and records every URL asked for."""

    def __init__(self, payload: bytes | None) -> None:
        self.payload = payload
        self.calls: list[str] = []

    def __call__(self, url: str) -> RawObject | None:
        self.calls.append(url)
        if url == wa_rcw.PUBLISH_INFO and self.payload is not None:
            return RawObject(1, url, b"", self.payload)
        return None


def _complete_walk(conn: Any, published: int, status: str = "succeeded") -> None:
    earlier = Run(conn, wa_rcw.ADAPTER, "live", WA, commit_every=None)
    earlier.counts["walk_complete"] = 1
    earlier.counts["rcw_published"] = published
    earlier.finish(status)


def test_an_unchanged_publish_date_skips_the_walk(conn: Any) -> None:
    ensure_state(conn, "wa")
    _complete_walk(conn, 20261204)
    run = Run(conn, wa_rcw.ADAPTER, "live", WA, commit_every=None)
    get = _PublishOnly(PUBLISH_XML)
    load_rcw(conn, run, get)
    assert get.calls == [wa_rcw.PUBLISH_INFO]
    assert run.counts["walk_skipped"] == 1
    assert run.counts["rcw_published"] == 20261204


@pytest.mark.parametrize(
    ("earlier", "status", "payload"),
    [
        (20260901, "succeeded", PUBLISH_XML),  # Washington published since the last walk
        (20261204, "partial", PUBLISH_XML),  # the last walk with this date did not finish clean
        (20261204, "succeeded", None),  # the publish info could not be read
    ],
)
def test_the_walk_runs_unless_a_clean_walk_saw_this_date(
    conn: Any, earlier: int, status: str, payload: bytes | None
) -> None:
    ensure_state(conn, "wa")
    _complete_walk(conn, earlier, status)
    run = Run(conn, wa_rcw.ADAPTER, "live", WA, commit_every=None)
    get = _PublishOnly(payload)
    with pytest.raises(RuntimeError, match="no listing"):
        load_rcw(conn, run, get)
    assert wa_rcw.ROOT in get.calls
    assert run.counts["walk_skipped"] == 0


def test_a_forced_or_partial_read_never_skips(conn: Any) -> None:
    ensure_state(conn, "wa")
    _complete_walk(conn, 20261204)
    for kwargs in ({"force": True}, {"titles": {"49"}}, {"max_files": 5}):
        run = Run(conn, wa_rcw.ADAPTER, "live", WA, commit_every=None)
        get = _PublishOnly(PUBLISH_XML)
        with pytest.raises(RuntimeError, match="no listing"):
            load_rcw(conn, run, get, **kwargs)  # type: ignore[arg-type]
        assert wa_rcw.PUBLISH_INFO not in get.calls
