"""Raw payloads first (AGENTS.md rule 3).

Every fetched payload goes to object storage under a key derived from its SHA-256, so
identical payloads share one object, and one ingest.raw_objects row records the URL, the fetch
time, and the hash before anything parses it.

Locally the store is a directory (KESTREL_RAW_DIR, default `data/raw` in the repo root, which
git ignores). On the worker server, with R2_ACCOUNT_ID set, it is R2 with the same keys
(`default_store`, decision 0005).
"""

from __future__ import annotations

import hashlib
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


class RawStore(Protocol):
    def put(self, key: str, payload: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...


class DirStore:
    def __init__(self, root: str | os.PathLike[str] | None = None):
        default = Path(__file__).resolve().parents[5] / "data" / "raw"
        self.root = Path(root or os.environ.get("KESTREL_RAW_DIR") or default)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError(f"bad object key: {key!r}")
        return path

    def put(self, key: str, payload: bytes) -> None:
        path = self._path(key)
        if path.exists():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        # One temporary name per process and thread: two writers storing the same key at
        # once (identical texts share one) must not rename each other's file away.
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(payload)
        tmp.replace(path)

    def replace(self, key: str, payload: bytes) -> None:
        self._path(key).unlink(missing_ok=True)
        self.put(key, payload)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).exists()


class R2Store:
    """The worker server's store: the R2 bucket the live runners use (R2_* settings), with
    the same keys as DirStore."""

    def __init__(self, r2: Any) -> None:
        self.r2 = r2  # kestrel_ingest.pipeline.raw_store.R2RawStore

    def put(self, key: str, payload: bytes) -> None:
        self.r2.put(key, payload, None)

    def replace(self, key: str, payload: bytes) -> None:
        kind = {"content-type": "application/octet-stream"}
        status = self.r2._request("PUT", key, payload, kind)
        if status >= 300:
            raise RuntimeError(f"R2 put {key}: HTTP {status}")

    def get(self, key: str) -> bytes:
        return bytes(self.r2.get(key))

    def exists(self, key: str) -> bool:
        return bool(self.r2._request("HEAD", key, b"", {}) == 200)


def default_store() -> RawStore:
    """R2 when R2_ACCOUNT_ID is set (the worker server), else the local directory, as the live
    runners choose. R2_BUCKET alone is not enough: .env.example sets it with no account."""
    if os.environ.get("R2_ACCOUNT_ID"):
        from kestrel_ingest.pipeline.raw_store import R2RawStore

        return R2Store(R2RawStore.from_env())
    return DirStore()


def object_key(sha256_hex: str) -> str:
    return f"sha256/{sha256_hex[:2]}/{sha256_hex}"


@dataclass(frozen=True)
class RawObject:
    id: int
    url: str
    sha256: bytes
    payload: bytes


def replace_payload(store: RawStore, payload: bytes) -> None:
    """Write a payload over the damaged object at its content key, which `put` leaves alone."""
    key = object_key(hashlib.sha256(payload).hexdigest())
    if isinstance(store, DirStore | R2Store):
        store.replace(key, payload)


def store_payload(store: RawStore, payload: bytes) -> None:
    """Put a payload in the store under its content key, before its row is written (rule 3)."""
    store.put(object_key(hashlib.sha256(payload).hexdigest()), payload)


def record_raw(
    conn: Any,
    store: RawStore,
    run_id: int,
    source: str,
    url: str,
    payload: bytes,
    http_status: int | None = 200,
    media_type: str | None = None,
    *,
    stored: bool = False,
) -> RawObject:
    """Store the payload, then write its ingest.raw_objects row. Returns the row.

    `stored=True` skips the put for a payload the caller already stored with `store_payload`
    (so threads can upload at once and share one connection only for the row, K-679)."""
    digest = hashlib.sha256(payload).digest()
    key = object_key(digest.hex())
    if not stored:
        store.put(key, payload)
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.raw_objects"
        " (run_id, source, url, http_status, media_type, bytes, sha256, object_key)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (run_id, source, url, http_status, media_type, len(payload), digest, key),
    )
    return RawObject(cur.fetchone()[0], url, digest, payload)


def latest_raw(conn: Any, store: RawStore, url: str) -> RawObject | None:
    """The newest stored payload for a URL, if its object is still in the store."""
    return raw_from_row(store, url, latest_raw_row(conn, url))


def latest_raw_row(conn: Any, url: str) -> tuple[int, bytes, str] | None:
    """The newest stored payload's row for a URL (id, sha256, object key): the database half of
    `latest_raw`, so a caller sharing one connection between threads can hold its lock for the
    query only and read the object outside it (K-687)."""
    cur = conn.cursor()
    cur.execute(
        "select id, sha256, object_key from ingest.raw_objects"
        " where url = %s and http_status = 200 order by fetched_at desc, id desc limit 1",
        (url,),
    )
    row = cur.fetchone()
    return None if not row else (int(row[0]), bytes(row[1]), str(row[2]))


def raw_from_row(store: RawStore, url: str, row: tuple[int, bytes, str] | None) -> RawObject | None:
    """The stored object for a `latest_raw_row` row, if it is still in the store."""
    if row is None or not store.exists(row[2]):
        return None
    return RawObject(row[0], url, row[1], store.get(row[2]))
