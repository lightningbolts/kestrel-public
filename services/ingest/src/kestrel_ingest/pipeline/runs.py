"""The run log, raw payload index, and cursors (ingest.runs, ingest.raw_objects, ingest.cursors)."""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Literal

from kestrel_ingest.db import bytes_received, defer
from kestrel_ingest.pipeline import cursor_copy, run_guard
from kestrel_ingest.pipeline.adapter import Cursor, RawObject
from kestrel_ingest.pipeline.raw_store import RawStore, object_key

RunKind = Literal["live", "backfill", "replay"]


def code_version() -> str:
    """The worker's git sha: KESTREL_CODE_VERSION on a host, else the checkout's HEAD."""
    env = os.environ.get("KESTREL_CODE_VERSION")
    if env:
        return env
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        )
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


# The bytes each open run's connection had received when it started (run id -> bytes_received).
_received: dict[int, tuple[int, int]] = {}


def start_run(conn: Any, adapter: str, jurisdiction_id: str | None, kind: RunKind) -> int:
    """Insert the run, with its owner (host and process id, decision 0110), and commit: two
    round trips. The owner went in a second update under a savepoint until K-287 (decision
    0365), four more."""
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version, host, pid)"
        " values (%s, %s, %s, %s, %s, %s) returning id",
        (adapter, jurisdiction_id, kind, code_version(), run_guard.host(), os.getpid()),
    )
    run_id = int(cur.fetchone()[0])
    conn.commit()
    # Closed as failed if the process ends before finish_run (decision 0110).
    run_guard.track(conn, run_id, owner=False)
    received = bytes_received(conn)
    if received is not None:
        _received[run_id] = received
    return run_id


def finish_run(
    conn: Any, run_id: int, status: str, counts: dict[str, int], errors: list[dict[str, str]]
) -> None:
    """Close the run and commit. The stored counts also carry `db_bytes_received`, the bytes the
    database sent on the run's connection since it started, the egress Supabase bills (K-1050);
    read from the socket, with no statement. Left out when the connection was replaced during the
    run or the socket cannot say."""
    before, now = _received.pop(run_id, None), bytes_received(conn)
    if before is not None and now is not None and now[0] == before[0]:
        counts = {**counts, "db_bytes_received": now[1] - before[1]}
    defer(
        conn.cursor(),
        "update ingest.runs set status = %s, finished_at = now(), counts = %s::jsonb,"
        " errors = %s::jsonb where id = %s",
        (status, json.dumps(counts, sort_keys=True), json.dumps(errors), run_id),
    )
    conn.commit()
    run_guard.untrack(run_id)


def store_raw(conn: Any, store: RawStore, run_id: int, raw: RawObject) -> dict[str, int]:
    """Step 1: write every payload to object storage and one ingest.raw_objects row each,
    before any parsing. Returns the raw_objects id per part name. The rows go in one statement
    (decision 0364)."""
    if not raw.parts:
        conn.commit()
        return {}
    keys = []
    for part in raw.parts:
        key = object_key(raw.ref.source, part.sha256)
        store.put(key, part.body, part.media_type)
        keys.append(key)
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.raw_objects"
        " (run_id, source, url, fetched_at, http_status, media_type, bytes, sha256, object_key)"
        " select %s, %s, x.u, x.f::timestamptz, x.h, x.m, x.b, x.s, x.k"
        " from unnest(%s::text[], %s::text[], %s::int[], %s::text[], %s::bigint[], %s::bytea[],"
        " %s::text[]) with ordinality as x(u, f, h, m, b, s, k, i) order by x.i"
        " returning id",
        (
            run_id,
            raw.ref.source,
            [part.url for part in raw.parts],
            [part.fetched_at.isoformat() for part in raw.parts],
            [part.http_status for part in raw.parts],
            [part.media_type for part in raw.parts],
            [len(part.body) for part in raw.parts],
            [part.sha256 for part in raw.parts],
            keys,
        ),
    )
    # Ids come from one sequence in the order of the rows, so sorted they follow the parts.
    row_ids = sorted(int(r[0]) for r in cur.fetchall())
    ids = {part.name: row_id for part, row_id in zip(raw.parts, row_ids, strict=True)}
    conn.commit()
    return ids


def load_cursor(conn: Any, adapter: str, jurisdiction_id: str) -> Cursor:
    """The stored cursor. The database sends it only when this host's copy (cursor_copy) is not
    the same text: a feed that starts every five minutes was sent up to a megabyte each time."""
    held = cursor_copy.read(adapter, jurisdiction_id)
    cur = conn.cursor()
    cur.execute(
        "select case when md5(c.t) = %s then null else c.t end"
        " from (select cursor::text as t from ingest.cursors"
        " where adapter = %s and jurisdiction_id = %s) c",
        (cursor_copy.checksum(held) if held is not None else "", adapter, jurisdiction_id),
    )
    row = cur.fetchone()
    conn.commit()
    if row is None:
        return Cursor()
    if row[0] is None and held is not None:
        return Cursor(json.loads(held))
    if isinstance(row[0], dict):  # a connection that decodes JSON itself
        return Cursor(row[0])
    cursor_copy.write(adapter, jurisdiction_id, row[0])
    return Cursor(json.loads(row[0]))


def save_cursor(conn: Any, adapter: str, jurisdiction_id: str, cursor: Cursor) -> None:
    defer(
        conn.cursor(),
        "insert into ingest.cursors (adapter, jurisdiction_id, cursor) values (%s, %s, %s::jsonb)"
        " on conflict (adapter, jurisdiction_id)"
        " do update set cursor = excluded.cursor, updated_at = now()",
        (adapter, jurisdiction_id, json.dumps(cursor.value, sort_keys=True)),
    )
    conn.commit()
    cursor_copy.write(adapter, jurisdiction_id, cursor_copy.jsonb_text(cursor.value))
