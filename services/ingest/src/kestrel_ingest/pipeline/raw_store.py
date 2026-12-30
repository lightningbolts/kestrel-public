"""Object storage for raw payloads (AGENTS.md rule 3, spec section 2).

Objects are content-addressed: the key is the payload's SHA-256, so identical payloads share
one object (schema.sql, ingest.raw_objects.object_key). Two stores:

* `LocalRawStore`: a directory, for local work and tests.
* `R2RawStore`: Cloudflare R2 through its S3 API, signed with AWS Signature Version 4 using
  only the standard library. Its HTTPS connection is kept open between requests
  (`kestrel_ingest.keepalive`), and a key it has stored or found once in this process is not
  asked about again: the key is the body's SHA-256, so the object cannot have changed (K-287,
  decision 0365). A key new to the process still costs a HEAD, and a PUT only when R2 does not
  have it, so an unchanged payload is never uploaded twice. R2 answers an occasional request
  with a 500 or a 503; a 5xx or a 429 is asked again up to `ATTEMPTS` times, 1, 2 and 4 seconds
  apart, before the payload's bill is failed for the run (K-297).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import threading
import time
import urllib.error
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from kestrel_ingest import keepalive


def object_key(source: str, sha256: bytes) -> str:
    hexd = sha256.hex()
    return f"raw/{source}/{hexd[:2]}/{hexd}"


class RawStore(Protocol):
    def put(self, key: str, body: bytes, media_type: str | None) -> None: ...
    def get(self, key: str) -> bytes: ...


class LocalRawStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def put(self, key: str, body: bytes, media_type: str | None) -> None:
        path = self.root / key
        if path.exists():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        # One temporary name per process and thread: two writers storing the same key at
        # once (identical texts share one) must not rename each other's file away.
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(body)
        tmp.replace(path)

    def get(self, key: str) -> bytes:
        return (self.root / key).read_bytes()


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def canonical_query(query: dict[str, str]) -> str:
    """A query string in SigV4 canonical form: sorted, every reserved character escaped."""
    return "&".join(
        f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(query.items())
    )


def sigv4_headers(
    method: str,
    host: str,
    path: str,
    headers: dict[str, str],
    payload_sha256: str,
    access_key: str,
    secret_key: str,
    region: str,
    when: datetime,
    service: str = "s3",
    query: dict[str, str] | None = None,
) -> dict[str, str]:
    """The headers of an AWS Signature Version 4 request, including Authorization.

    Send the request's query parameters as `canonical_query(query)` so the signature matches.
    """
    amz_date = when.strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    all_headers = {k.lower(): v.strip() for k, v in headers.items()}
    all_headers["host"] = host
    all_headers["x-amz-content-sha256"] = payload_sha256
    all_headers["x-amz-date"] = amz_date
    names = sorted(all_headers)
    canonical = "\n".join(
        [
            method,
            quote(path, safe="/-_.~"),
            canonical_query(query or {}),
            "".join(f"{n}:{all_headers[n]}\n" for n in names),
            ";".join(names),
            payload_sha256,
        ]
    )
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()]
    )
    key = _hmac(
        _hmac(_hmac(_hmac(f"AWS4{secret_key}".encode(), day), region), service), "aws4_request"
    )
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    all_headers["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
        f"SignedHeaders={';'.join(names)}, Signature={signature}"
    )
    return all_headers


class R2RawStore:
    """R2 bucket from R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET."""

    # Keys known to be stored, kept for the life of the process up to this many.
    SEEN_MAX = 100_000
    # A 5xx or 429 from R2 is asked again; the last answer stands after this many tries.
    ATTEMPTS = 4

    def __init__(
        self,
        account_id: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        *,
        endpoint: str | None = None,
        pool: keepalive.Pool | None = None,
    ) -> None:
        self.host = f"{account_id}.r2.cloudflarestorage.com"
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = bucket
        # `endpoint` (scheme://host:port) is for tests against a local server; the signature
        # still names `host`.
        self.endpoint = endpoint or f"https://{self.host}"
        self.pool = pool or keepalive.Pool()
        self._seen: set[str] = set()
        self._seen_lock = threading.Lock()
        self.sleep = time.sleep  # tests replace it

    @classmethod
    def from_env(cls) -> R2RawStore:
        return cls(
            os.environ["R2_ACCOUNT_ID"],
            os.environ["R2_ACCESS_KEY_ID"],
            os.environ["R2_SECRET_ACCESS_KEY"],
            os.environ["R2_BUCKET"],
        )

    def _request(self, method: str, key: str, body: bytes, headers: dict[str, str]) -> int:
        """The status of a HEAD or PUT, after asking again on a 5xx or a 429 (K-297). Each
        try is signed afresh, since the signature carries the time."""
        path = f"/{self.bucket}/{key}"
        digest = hashlib.sha256(body).hexdigest()
        status = 0
        for attempt in range(self.ATTEMPTS):
            if attempt:
                self.sleep(2 ** (attempt - 1))
            signed = sigv4_headers(
                method,
                self.host,
                path,
                headers,
                digest,
                self.access_key,
                self.secret_key,
                "auto",
                datetime.now(UTC),
            )
            status = self._send(method, path, body if method == "PUT" else None, signed).status
            if status < 500 and status != 429:
                break
        return status

    def _send(
        self, method: str, path: str, body: bytes | None, headers: dict[str, str]
    ) -> keepalive.Reply:
        return self.pool.request(
            method,
            f"{self.endpoint}{quote(path, safe='/-_.~')}",
            body=body,
            headers=headers,
            timeout=60,
        )

    def get(self, key: str) -> bytes:
        """Read an object back (the text jobs read stored bill text, K-12). A 5xx or a 429 is
        asked again as a put is: R2 refused one read of thousands with a 429 during parallel
        statute loads, and that one read failed the whole code (K-696)."""
        path = f"/{self.bucket}/{key}"
        for attempt in range(self.ATTEMPTS):
            if attempt:
                self.sleep(2 ** (attempt - 1))
            signed = sigv4_headers(
                "GET",
                self.host,
                path,
                {},
                hashlib.sha256(b"").hexdigest(),
                self.access_key,
                self.secret_key,
                "auto",
                datetime.now(UTC),
            )
            reply = self._send("GET", path, None, signed)
            if reply.status < 500 and reply.status != 429:
                break
        if reply.status >= 300:
            raise urllib.error.HTTPError(
                f"{self.endpoint}{path}", reply.status, "R2 get", reply.headers, None
            )
        return reply.body

    def _saw(self, key: str) -> None:
        with self._seen_lock:
            if len(self._seen) >= self.SEEN_MAX:
                self._seen.clear()
            self._seen.add(key)

    def put(self, key: str, body: bytes, media_type: str | None) -> None:
        if key in self._seen:
            return  # content-addressed: stored or found earlier in this process
        if self._request("HEAD", key, b"", {}) == 200:
            self._saw(key)
            return  # content-addressed: already stored
        status = self._request(
            "PUT", key, body, {"content-type": media_type or "application/octet-stream"}
        )
        if status >= 300:
            raise RuntimeError(f"R2 put {key}: HTTP {status}")
        self._saw(key)
