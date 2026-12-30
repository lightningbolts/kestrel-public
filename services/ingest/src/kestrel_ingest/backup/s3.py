"""A minimal S3 client for one bucket: put, get, head, list, delete.

Cloudflare R2 speaks the S3 API. Requests are signed with AWS Signature Version 4 by
`kestrel_ingest.pipeline.raw_store.sigv4_headers`, using only the standard library, so the
backup job adds no dependency (AGENTS.md section 7). Any S3-compatible store works: pass its
endpoint. A file over 5 GiB (the single-PUT limit) goes up as a multipart upload: the map
basemap at street level is about 20 GB (K-723).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from kestrel_ingest.pipeline.raw_store import canonical_query, sigv4_headers

MAX_SINGLE_PUT = 5 * 1024**3
# Multipart parts are read into memory one at a time. R2 wants every part but the last the same
# size, at least 5 MiB; 10,000 parts at most, so 128 MiB parts carry up to 1.25 TB.
PART_SIZE = 128 * 1024**2
PART_TRIES = 3
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"


class S3Error(RuntimeError):
    pass


def open_private(path: Path) -> Any:
    """Open `path` for writing, readable by its owner only (mode 600), whatever the umask.

    Backups hold customer lists, notes, and account data, so a copy on disk must not be
    readable by other users of the host. An existing file is truncated and tightened too.
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    return os.fdopen(fd, "wb")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class S3Bucket:
    """One bucket at an S3 endpoint, addressed path-style (https://host/bucket/key)."""

    def __init__(
        self,
        endpoint: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "auto",
        timeout: float = 300,
        part_size: int = PART_SIZE,
        single_put_limit: int = MAX_SINGLE_PUT,
    ) -> None:
        parts = urlsplit(endpoint)
        if parts.scheme not in ("https", "http") or not parts.netloc:
            raise ValueError(f"bad S3 endpoint: {endpoint!r}")
        self.scheme = parts.scheme
        self.host = parts.netloc
        self.bucket = bucket
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region
        self.timeout = timeout
        self.part_size = part_size
        self.single_put_limit = single_put_limit

    def _open(
        self,
        method: str,
        key: str,
        *,
        query: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        body: Any = None,
        payload_sha256: str = EMPTY_SHA256,
        length: int | None = None,
    ) -> Any:
        path = f"/{self.bucket}/{key}" if key else f"/{self.bucket}"
        signed = sigv4_headers(
            method,
            self.host,
            path,
            headers or {},
            payload_sha256,
            self.access_key,
            self.secret_key,
            self.region,
            datetime.now(UTC),
            query=query,
        )
        if length is not None:
            signed["content-length"] = str(length)
        url = f"{self.scheme}://{self.host}{quote(path, safe='/-_.~')}"
        if query:
            url += "?" + canonical_query(query)
        req = urllib.request.Request(url, data=body, method=method, headers=signed)
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as err:
            detail = err.read(500).decode("utf-8", "replace") if method != "HEAD" else ""
            raise S3Error(f"{method} {path}: HTTP {err.code} {detail}".strip()) from err

    def put_file(
        self,
        key: str,
        path: Path,
        content_type: str,
        metadata: dict[str, str] | None = None,
        cache_control: str | None = None,
    ) -> None:
        size = path.stat().st_size
        headers = {"content-type": content_type}
        if cache_control:
            headers["cache-control"] = cache_control
        headers.update({f"x-amz-meta-{k}": v for k, v in (metadata or {}).items()})
        if size > self.single_put_limit:
            self._put_multipart(key, path, headers)
            return
        with path.open("rb") as f:
            with self._open(
                "PUT",
                key,
                headers=headers,
                body=f,
                payload_sha256=file_sha256(path),
                length=size,
            ):
                pass

    def _put_multipart(self, key: str, path: Path, headers: dict[str, str]) -> None:
        """Create, send each part (each tried up to PART_TRIES times), complete; abort on failure,
        so no half-written object or orphaned parts stay in the bucket."""
        with self._open("POST", key, query={"uploads": ""}, headers=headers) as resp:
            upload_id = ET.fromstring(resp.read()).findtext(f"{_NS}UploadId")
        if not upload_id:
            raise S3Error(f"POST {key}?uploads: no UploadId")
        try:
            etags: list[str] = []
            with path.open("rb") as f:
                for number in range(1, 10_001):
                    part = f.read(self.part_size)
                    if not part and number > 1:
                        break
                    etags.append(self._put_part(key, upload_id, number, part))
                    if len(part) < self.part_size:
                        break
            done = "".join(
                f"<Part><PartNumber>{n}</PartNumber><ETag>{tag}</ETag></Part>"
                for n, tag in enumerate(etags, 1)
            )
            body = f"<CompleteMultipartUpload>{done}</CompleteMultipartUpload>".encode()
            with self._open(
                "POST",
                key,
                query={"uploadId": upload_id},
                headers={"content-type": "application/xml"},
                body=body,
                payload_sha256=hashlib.sha256(body).hexdigest(),
                length=len(body),
            ) as resp:
                reply = resp.read()
            # S3 can answer 200 with an error in the body when completing.
            if b"<Error>" in reply:
                raise S3Error(f"complete {key}: {reply[:500].decode('utf-8', 'replace')}")
        except BaseException:
            try:
                with self._open("DELETE", key, query={"uploadId": upload_id}):
                    pass
            except S3Error:
                pass
            raise

    def _put_part(self, key: str, upload_id: str, number: int, part: bytes) -> str:
        digest = hashlib.sha256(part).hexdigest()
        query = {"partNumber": str(number), "uploadId": upload_id}
        for attempt in range(1, PART_TRIES + 1):
            try:
                with self._open(
                    "PUT", key, query=query, body=part, payload_sha256=digest, length=len(part)
                ) as resp:
                    etag = resp.headers.get("etag")
                if not etag:
                    raise S3Error(f"PUT {key} part {number}: no ETag")
                return str(etag)
            except (S3Error, OSError):
                if attempt == PART_TRIES:
                    raise
        raise AssertionError("unreachable")

    def head(self, key: str) -> Message | None:
        """The object's headers, or None if it does not exist."""
        try:
            with self._open("HEAD", key) as resp:
                return resp.headers  # type: ignore[no-any-return]
        except S3Error as err:
            if " HTTP 404" in str(err):
                return None
            raise

    def get_file(self, key: str, path: Path) -> Message:
        """Download an object to `path`. Returns its headers (metadata included)."""
        with self._open("GET", key) as resp, open_private(path) as f:
            shutil.copyfileobj(resp, f, 1 << 20)
            return resp.headers  # type: ignore[no-any-return]

    def delete(self, key: str) -> None:
        with self._open("DELETE", key):
            pass

    def list(self, prefix: str) -> list[str]:
        """Every key under `prefix`, in key order (ListObjectsV2, all pages)."""
        keys: list[str] = []
        token = None
        while True:
            query = {"list-type": "2", "prefix": prefix}
            if token:
                query["continuation-token"] = token
            with self._open("GET", "", query=query) as resp:
                root = ET.fromstring(resp.read())
            keys += [el.text or "" for el in root.iter(f"{_NS}Key")]
            truncated = root.findtext(f"{_NS}IsTruncated") == "true"
            token = root.findtext(f"{_NS}NextContinuationToken")
            if not truncated or not token:
                return sorted(keys)
