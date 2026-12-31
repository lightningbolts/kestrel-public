"""K-184 California version text from the pubinfo zips, against a scratch database (decision 0272).

The recorded full dump of November 26 holds each fixture version's `.lob` XML. The "before" dump
the K-109 tests build has none (`write_zip` writes tables only), as a zip whose XML went missing
would. No test calls the host (rule 14).
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import signal
import threading
import time
import uuid
import zipfile
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.ca_leginfo import text as ca_text
from kestrel_ingest.adapters.ca_leginfo.parse import SOURCE
from kestrel_ingest.adapters.ca_leginfo.pubinfo import read_zip
from kestrel_ingest.identity import CA
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text.fetch import publish_text, text_key
from kestrel_ingest.text.pdf_lines import BillText
from wa_wslws.conftest import DB, HOST, admin_sql, connect, scratch_dbs

from fast.kit import ReplayHttp, assert_changes, assert_idempotent, assert_silent_backfill, count
from fast.test_k109_ca_db import (
    EXPECTED_FULL,
    FIXTURES,
    NOV25,
    NOV27,
    after,
    backfill,
    before,
    cursor,
    recorded,
    routes,
    run,
    set_cursor,
)

VERSIONS = (
    "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
    " where b.jurisdiction_id = %s and v.removed_at is null"
)
WITH_TEXT = VERSIONS + " and v.text_object_key is not null"
CA_TEXT_JOBS = (
    "select count(*) from ingest.jobs j join core.bill_versions v"
    " on v.id = (j.payload ->> 'version_id')::uuid join core.bills b on b.id = v.bill_id"
    " where b.jurisdiction_id = %s and j.kind = %s"
)


def state_of(conn: Any) -> list[tuple[Any, ...]]:
    """Everything a text write touches, to compare before and after a run."""
    cur = conn.cursor()
    out: list[tuple[Any, ...]] = []
    for sql in (
        "select b.identifier, b.content_hash, b.changed_at from core.bills b"
        " where b.jurisdiction_id = %s order by 1",
        "select v.url, v.text_sha256, v.text_object_key, v.pdf_object_key from core.bill_versions v"
        " join core.bills b on b.id = v.bill_id where b.jurisdiction_id = %s order by 1",
        "select count(*) from core.bill_version_sections s join core.bill_versions v"
        " on v.id = s.version_id join core.bills b on b.id = v.bill_id"
        " where b.jurisdiction_id = %s",
        "select count(*) from core.bill_version_diffs d join core.bill_versions v"
        " on v.id = d.to_version_id join core.bills b on b.id = v.bill_id"
        " where b.jurisdiction_id = %s",
        "select kind, dedupe_key from ingest.jobs where %s <> '' order by 1, 2",
        "select bill_id, updated_at from ingest.ca_pubinfo_bills where %s <> '' order by 1",
    ):
        cur.execute(sql, (CA,))
        out.extend(tuple(r) for r in cur.fetchall())
    conn.commit()
    return out


def _expected_text(version_id: str) -> str:
    body = (FIXTURES / "pubinfo_daily_Thu.zip").read_bytes()
    (row,) = [r for r in read_zip(body)["BILL_VERSION_TBL"] if r["bill_version_id"] == version_id]
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        return ca_text.extract(z.read(str(row["bill_xml"]))).text


def _stored_text(conn: Any, store: LocalRawStore, version_id: str) -> str:
    cur = conn.cursor()
    cur.execute(
        "select text_sha256, text_object_key from core.bill_versions where url like %s",
        (f"%version={version_id}",),
    )
    sha, key = cur.fetchone()
    conn.commit()
    assert key == text_key(bytes(sha))
    return store.get(key).decode("utf-8")


def test_a_first_load_with_xml_writes_every_versions_text_silently(
    conn: Any, store: LocalRawStore
) -> None:
    result = run(conn, store, ReplayHttp(routes(full=after())), NOV27)
    assert_silent_backfill(conn, result)
    versions = count(conn, VERSIONS, CA)
    assert versions == 34 and count(conn, WITH_TEXT, CA) == versions
    assert result.counts["texts_written"] == versions
    assert _stored_text(conn, store, "20250SB1690CHP") == _expected_text("20250SB1690CHP")
    # The text pipeline's own follow-ups ran: sections, neighbour diffs, summary jobs.
    assert count(conn, CA_TEXT_JOBS, CA, "summarize") == versions
    assert count(conn, CA_TEXT_JOBS, CA, "fetch_text") == 0
    # Only the dump was stored raw; its key is each version's source document.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 1
    cur = conn.cursor()
    cur.execute("select object_key from ingest.raw_objects where source = %s", (SOURCE,))
    (raw_key,) = cur.fetchone()
    cur.execute(
        "select count(*) from core.bill_versions where pdf_object_key = %s and text_from_ocr"
        " = false and page_count is null",
        (raw_key,),
    )
    assert cur.fetchone()[0] == versions
    conn.commit()


def test_the_weekly_dump_adds_the_text_a_zip_left_out(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)  # the "before" dump carries no XML
    assert count(conn, WITH_TEXT, CA) == 0
    run(conn, store, ReplayHttp(routes(full=before())), NOV25)
    hashes = {r[0]: r[1:] for r in state_of(conn) if len(r) == 3 and r[0] != "SB 16"}
    result = run(conn, store, ReplayHttp(routes(full=after())), NOV27)
    # The text records no event: only SB 16's chaptered version is new (K-109).
    assert_changes(conn, result, EXPECTED_FULL)
    assert result.counts["full_check_differences"] == 1
    assert count(conn, WITH_TEXT, CA) == count(conn, VERSIONS, CA) == 34
    # No bill's hash or change time moved for its text (rule 4).
    after_hashes = {r[0]: r[1:] for r in state_of(conn) if len(r) == 3 and r[0] in hashes}
    assert after_hashes == hashes
    # SB 16's new version is never sent to the leginfo host (K-184).
    assert count(conn, CA_TEXT_JOBS, CA, "fetch_text") == 0
    assert _stored_text(conn, store, "20250SB1698AMD") == _expected_text("20250SB1698AMD")


def test_the_same_zip_twice_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    run(conn, store, ReplayHttp(routes(full=after())), NOV27)
    before_state = state_of(conn)
    # With the validators lost and the check due, the same dump is read again.
    state = cursor(conn)
    state.update(validators={}, full_checked_at=None)
    set_cursor(conn, state)
    again = run(conn, store, ReplayHttp(routes(full=after())), NOV27)
    assert_idempotent(conn, again)
    assert again.counts["full_check_differences"] == 0
    assert again.counts["texts_read"] == 0 and again.counts["texts_written"] == 0
    assert state_of(conn) == before_state


def test_the_command_line_fills_versions_core_already_holds(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)  # versions with no text, as Open States left California's
    url = "https://downloads.leginfo.legislature.ca.gov/pubinfo_2025.zip"
    client = ReplayHttp({url: recorded("pubinfo_daily_Thu.zip")})
    _, counts, errors = ca_text.load_zip(conn, store, client, url)
    assert errors == []
    with_text = count(conn, WITH_TEXT, CA)
    assert with_text == count(conn, VERSIONS, CA) == counts["texts_written"] == 33
    assert count(conn, "select count(*) from core.bill_events where %s <> ''", CA) == 0
    snapshot = state_of(conn)
    _, again, errors = ca_text.load_zip(conn, store, client, url)
    assert errors == [] and again["texts_written"] == 0 and again["text_unchanged"] == 33
    assert state_of(conn) == snapshot


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _timeless(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """The rows without their load times and row ids, which differ between two databases."""
    return sorted(
        (
            tuple(
                _UUID.sub("<id>", v) if isinstance(v, str) else v
                for v in r
                if not isinstance(v, datetime)
            )
            for r in rows
        ),
        key=repr,
    )


def test_the_command_line_writes_the_same_in_parallel(
    scratch_db: str, conn: Any, store: LocalRawStore
) -> None:
    """Many uploads and writers at once write exactly what one at a time writes: every text,
    section, diff and follow-up job, with no event, and every writer's connection is closed."""
    backfill(conn, store)
    url = "https://downloads.leginfo.legislature.ca.gov/pubinfo_2025.zip"
    client = ReplayHttp({url: recorded("pubinfo_daily_Thu.zip")})
    opened: list[Any] = []

    def open_one() -> Any:
        c = connect(scratch_db)
        opened.append(c)
        return c

    _, counts, errors = ca_text.load_zip(
        conn, store, client, url, connect=open_one, writers=3, uploads=4
    )
    assert errors == [] and len(opened) == 3
    assert count(conn, WITH_TEXT, CA) == count(conn, VERSIONS, CA) == counts["texts_written"] == 33
    assert count(conn, "select count(*) from core.bill_events where %s <> ''", CA) == 0
    parallel = _timeless(state_of(conn))

    # The same zip into a second scratch database, one at a time.
    other = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{other}" template "{DB}"')
    try:
        alone_conn = connect(other)
        try:
            backfill(alone_conn, store)
            _, alone, errors = ca_text.load_zip(alone_conn, store, client, url)
            assert errors == [] and alone == counts
            assert _timeless(state_of(alone_conn)) == parallel
        finally:
            alone_conn.close()
    finally:
        scratch_dbs.release(other)


def test_a_writer_that_cannot_connect_fails_only_its_bills(
    scratch_db: str, conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    url = "https://downloads.leginfo.legislature.ca.gov/pubinfo_2025.zip"
    client = ReplayHttp({url: recorded("pubinfo_daily_Thu.zip")})
    tries = iter([True, False])

    def flaky() -> Any:
        if next(tries):
            return connect(scratch_db)
        raise OSError("connection refused")

    _, counts, errors = ca_text.load_zip(conn, store, client, url, connect=flaky, writers=2)
    written = count(conn, WITH_TEXT, CA)
    assert errors and all("connection refused" in e["error"] for e in errors)
    assert 0 < written == counts["texts_written"] < 33
    # The next run fills the rest.
    _, again, errors = ca_text.load_zip(conn, store, client, url)
    assert errors == [] and again["texts_written"] == 33 - written
    assert count(conn, WITH_TEXT, CA) == 33


# --- review fixes: retries, archives, drafts, caches (decision 0272) ----------------------------

SB16_AMD = "20250SB1698AMD"


def _version(conn: Any, version_id: str) -> tuple[str, str, str]:
    cur = conn.cursor()
    cur.execute(
        "select id::text, bill_id::text, url from core.bill_versions where url like %s",
        (f"%version={version_id}",),
    )
    row = cur.fetchone()
    conn.commit()
    return row[0], row[1], row[2]


def _sha(conn: Any, version_id: str) -> bytes:
    cur = conn.cursor()
    cur.execute(
        "select text_sha256 from core.bill_versions where url like %s", (f"%version={version_id}",)
    )
    (sha,) = cur.fetchone()
    conn.commit()
    return bytes(sha) if sha is not None else b""


class _FailsOnce:
    """The raw store, with one text read failing once, as an object storage outage would."""

    def __init__(self, store: LocalRawStore, key: str) -> None:
        self.store, self.key, self.failed = store, key, False

    def __getattr__(self, name: str) -> Any:
        return getattr(self.store, name)

    def get(self, key: str) -> bytes:
        if key == self.key and not self.failed:
            self.failed = True
            raise OSError("object storage timed out")
        return self.store.get(key)


def test_a_text_that_failed_is_written_by_the_next_run(conn: Any, store: LocalRawStore) -> None:
    sha = hashlib.sha256(_expected_text(SB16_AMD).encode()).digest()
    flaky = _FailsOnce(store, text_key(sha))
    first = run(conn, flaky, ReplayHttp(routes(full=after())), NOV27)  # type: ignore[arg-type]
    assert flaky.failed
    assert [e["error"] for e in first.errors] == ["OSError: object storage timed out"]
    assert _sha(conn, SB16_AMD) == b""
    state = cursor(conn)
    # The bill itself is committed, so the backfill closes; only its text waits.
    assert state["pending"] == {} and "backfill" not in state
    assert state["text_retry"] == ["202520260SB16"]
    # The next run reads the same dump, unchanged, and still writes the text.
    again = run(conn, flaky, ReplayHttp(routes(full=after())), NOV27)  # type: ignore[arg-type]
    assert again.errors == [] and again.counts["texts_written"] == 1
    assert _sha(conn, SB16_AMD) == sha
    assert "text_retry" not in cursor(conn)
    assert count(conn, "select count(*) from core.bill_events where %s <> ''", CA) == 0


def test_the_command_line_never_replaces_text_core_already_has(
    conn: Any, store: LocalRawStore
) -> None:
    run(conn, store, ReplayHttp(routes(full=after())), NOV27)
    version_id, bill_id, url = _version(conn, SB16_AMD)
    newer = _expected_text(SB16_AMD) + "\nA later correction."
    publish_text(
        conn,
        store,
        bill_id=bill_id,
        version_id=version_id,
        url=url,
        text=BillText(newer, (), None),
        source_object_key=None,
        replace=True,
    )
    archive = "https://downloads.leginfo.legislature.ca.gov/pubinfo_2025.zip"
    client = ReplayHttp({archive: recorded("pubinfo_daily_Thu.zip")})
    _, counts, errors = ca_text.load_zip(conn, store, client, archive)
    assert errors == [] and counts["texts_written"] == 0 and counts["text_kept"] == 1
    assert _sha(conn, SB16_AMD) == hashlib.sha256(newer.encode()).digest()


@pytest.fixture
def admin(scratch_db: str) -> Iterator[pg8000.dbapi.Connection]:
    """The local superuser, for the app rows a workspace would write (the normalizer cannot)."""
    c = pg8000.dbapi.connect(host=HOST, database=scratch_db, user="kestrel", password="kestrel")
    c.autocommit = True
    try:
        yield c
    finally:
        c.close()


def _one(cur: Any, sql: str, *args: Any) -> Any:
    cur.execute(sql, args)
    return cur.fetchone()[0]


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[4] / "packages/schema/drizzle").exists(),
    reason="open-core mode: requires app schema",
)
def test_a_corrected_text_keeps_the_sections_saved_drafts_use(
    conn: Any, store: LocalRawStore, admin: Any
) -> None:
    run(conn, store, ReplayHttp(routes(full=after())), NOV27)
    version_id, bill_id, url = _version(conn, SB16_AMD)
    cur = conn.cursor()
    cur.execute(
        "select id::text, heading from core.bill_version_sections"
        " where version_id = %s order by ordinal",
        (version_id,),
    )
    ids = {heading: sid for sid, heading in cur.fetchall()}
    assert list(ids)[-2:] == ["SEC. 5.", "SEC. 6."]
    conn.commit()
    # A saved draft has edits to SECTION 1 and to SEC. 6.
    app = admin.cursor()
    user = _one(
        app,
        "insert into app.users (auth_user_id, email) values ('k184', 'k184@example.test')"
        " returning id",
    )
    workspace = _one(
        app,
        "insert into app.workspaces (slug, name, created_by) values ('k184', 'K-184', %s)"
        " returning id",
        user,
    )
    draft = _one(
        app,
        "insert into app.amendment_drafts (workspace_id, bill_version_id, title, author_id)"
        " values (%s, %s, 'Housing', %s) returning id",
        workspace,
        version_id,
        user,
    )
    for heading in ("SECTION 1.", "SEC. 6."):
        app.execute(
            "insert into app.draft_revisions (workspace_id, draft_id, section_id, body, author_id)"
            " values (%s, %s, %s, 'edited', %s)",
            (workspace, draft, ids[heading], user),
        )
    # Caches made from the old text.
    cur.execute(
        "insert into core.detailed_summaries"
        " (version_id, prompt_version, model, body, input_chars, text_chars)"
        " values (%s, 'p1', 'm', '{}'::jsonb, 1, 1)",
        (version_id,),
    )
    cur.execute(
        "insert into core.bill_minhash"
        " (bill_id, version_id, minhash_version, shingles, signature, bands)"
        " values (%s, %s, 'v1', 1, '{1}', '{1}')",
        (bill_id, version_id),
    )
    conn.commit()
    # A correction rewords SEC. 2 and drops SEC. 5 and SEC. 6.
    old = _expected_text(SB16_AMD)
    cut = old[: old.index("\nSEC. 5.")]

    def correct(note: str) -> None:
        done = publish_text(
            conn,
            store,
            bill_id=bill_id,
            version_id=version_id,
            url=url,
            text=BillText(
                cut.replace("SEC. 2. Section 65583", f"SEC. 2. Section 65583 {note}"), (), None
            ),
            source_object_key=None,
            replace=True,
        )
        assert done.fetched

    def sections() -> dict[str, tuple[str, str]]:
        cur.execute(
            "select heading, id::text, body from core.bill_version_sections"
            " where version_id = %s order by ordinal",
            (version_id,),
        )
        return {heading: (sid, body) for heading, sid, body in cur.fetchall()}

    before = sections()
    correct("(corrected)")
    assert (
        _sha(conn, SB16_AMD)
        == hashlib.sha256(
            cut.replace("SEC. 2. Section 65583", "SEC. 2. Section 65583 (corrected)").encode()
        ).digest()
    )
    # A version a draft uses keeps every section as it was, ids and bodies, so a saved edit is
    # never matched by position to another provision (decision 0280). The text is still new.
    assert sections() == before
    assert _one(app, "select count(*) from app.draft_revisions where draft_id = %s", draft) == 2
    # The detailed summary and the related-bills signature describe the old text, so they go.
    sql = "select count(*) from core.detailed_summaries where version_id = %s"
    assert _one(cur, sql, version_id) == 0
    assert (
        _one(cur, "select count(*) from core.bill_minhash where version_id = %s", version_id) == 0
    )
    conn.commit()
    # A rebased draft keeps its edits in amendment_drafts.sections with no revision row; it still
    # holds the version's sections.
    app.execute("delete from app.draft_revisions where draft_id = %s", (draft,))
    correct("(corrected again)")
    assert sections() == before
    # With no draft on the version, a correction splits the sections again.
    app.execute("delete from app.amendment_drafts where id = %s", (draft,))
    correct("(corrected once more)")
    after_rows = sections()
    assert "SEC. 5." not in after_rows and "SEC. 6." not in after_rows
    assert "(corrected once more)" in after_rows["SEC. 2."][1]
    conn.commit()


def _docs_of_zip(store: LocalRawStore) -> Any:
    body = (FIXTURES / "pubinfo_daily_Thu.zip").read_bytes()
    rows = read_zip(body, tables=("BILL_VERSION_TBL",))["BILL_VERSION_TBL"]
    texts = ca_text.read_texts(store, body, rows, {}, "ca/zip", Counter())
    return ca_text.docs_of(rows, texts)


def test_a_failed_batch_is_reported_so_the_run_is_not_complete(
    scratch_db: str, conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    url = "https://downloads.leginfo.legislature.ca.gov/pubinfo_2025.zip"
    client = ReplayHttp({url: recorded("pubinfo_daily_Thu.zip")})
    real = ca_text.publish
    bad: set[str] = set()

    def lookup_fails_once(c: Any, s: Any, part: Any, counts: Any, **kw: Any) -> Any:
        if not bad:
            bad.update(part)
            raise OSError("statement timeout")
        return real(c, s, part, counts, **kw)

    monkeypatch.setattr(ca_text, "publish", lookup_fails_once)
    run_id, counts, errors = ca_text.load_zip(
        conn, store, client, url, connect=lambda: connect(scratch_db), writers=2
    )
    assert bad and {e["ref"] for e in errors} == bad
    assert all("statement timeout" in e["error"] for e in errors)
    cur = conn.cursor()
    cur.execute("select status from ingest.runs where id = %s", (run_id,))
    assert cur.fetchone()[0] == "partial"
    conn.commit()
    assert count(conn, WITH_TEXT, CA) < 33


def test_a_stop_ends_every_writer_and_is_raised(
    scratch_db: str, conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run guard raises SystemExit in the main thread on TERM; the writers stop after their
    current batch instead of writing the rest."""
    backfill(conn, store)
    real = ca_text.publish
    calls: list[int] = []

    def term_on_first(c: Any, s: Any, part: Any, counts: Any, **kw: Any) -> Any:
        calls.append(len(part))
        if len(calls) == 1:
            os.kill(os.getpid(), signal.SIGUSR1)
            time.sleep(1.5)  # the main thread's timed wait sees the signal meanwhile
        return real(c, s, part, counts, **kw)

    def on_usr1(signum: int, frame: Any) -> None:
        raise SystemExit(143)

    old = signal.signal(signal.SIGUSR1, on_usr1)
    monkeypatch.setattr(ca_text, "publish", term_on_first)
    try:
        with pytest.raises(SystemExit):
            ca_text.publish_in_parallel(
                lambda: connect(scratch_db),
                store,
                _docs_of_zip(store),
                Counter(),
                writers=1,
                batch=1,
            )
    finally:
        signal.signal(signal.SIGUSR1, old)
    assert 1 <= len(calls) <= 2
    assert not [
        t for t in threading.enumerate() if t.name.startswith("ca-text-writer") and t.is_alive()
    ]
