"""An in-memory S3 server on 127.0.0.1, for tests only. Tests never call real R2.

It serves one bucket with PUT, GET, HEAD, DELETE, ListObjectsV2 (with paging), and multipart
uploads (create, part, complete, abort), and it
checks each request's SigV4 signature and payload hash, answering 403 on a mismatch, so a
signing bug fails the test instead of passing silently.
"""

from __future__ import annotations

import hashlib
import re
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit
from xml.sax.saxutils import escape

from kestrel_ingest.backup.s3 import S3Bucket
from kestrel_ingest.pipeline.raw_store import sigv4_headers

_AUTH = re.compile(
    r"AWS4-HMAC-SHA256 Credential=([^/]+)/[^,]+, SignedHeaders=([^,]+), Signature=(\w+)"
)


class FakeS3:
    def __init__(
        self, bucket: str = "kestrel-backups", access_key: str = "test", secret_key: str = "secret"
    ) -> None:
        self.bucket_name = bucket
        self.access_key = access_key
        self.secret_key = secret_key
        self.objects: dict[str, tuple[bytes, dict[str, str]]] = {}
        self.page_size = 1000
        self.requests: list[str] = []
        # Open multipart uploads: id -> (key, headers given on create, part number -> bytes).
        self.uploads: dict[str, tuple[str, dict[str, str], dict[int, bytes]]] = {}
        # Part numbers to refuse once each with a 500, to test the retry.
        self.fail_parts: list[int] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def client(self, secret_key: str | None = None, **kw: Any) -> S3Bucket:
        return S3Bucket(
            self.endpoint, self.bucket_name, self.access_key, secret_key or self.secret_key, **kw
        )

    def __enter__(self) -> FakeS3:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def _reply(
                self, code: int, body: bytes = b"", headers: dict[str, str] | None = None
            ) -> None:
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                if "content-length" not in (headers or {}):
                    self.send_header("content-length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _authorized(self, body: bytes) -> bool:
                m = _AUTH.fullmatch(self.headers.get("authorization", ""))
                if not m or m.group(1) != fake.access_key:
                    return False
                if self.headers.get("x-amz-content-sha256") != hashlib.sha256(body).hexdigest():
                    return False
                url = urlsplit(self.path)
                signed = m.group(2).split(";")
                extra = {
                    n: self.headers.get(n, "")
                    for n in signed
                    if n not in ("host", "x-amz-date", "x-amz-content-sha256")
                }
                when = datetime.strptime(self.headers["x-amz-date"], "%Y%m%dT%H%M%SZ")
                expected = sigv4_headers(
                    self.command,
                    self.headers["host"],
                    unquote(url.path),
                    extra,
                    self.headers["x-amz-content-sha256"],
                    fake.access_key,
                    fake.secret_key,
                    "auto",
                    when.replace(tzinfo=UTC),
                    query=dict(parse_qsl(url.query, keep_blank_values=True)),
                )
                return expected["authorization"] == self.headers["authorization"]

            def _handle(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length) if length else b""
                fake.requests.append(f"{self.command} {self.path}")
                if not self._authorized(body):
                    self._reply(403, b"<Error><Code>SignatureDoesNotMatch</Code></Error>")
                    return
                url = urlsplit(self.path)
                bucket, _, key = unquote(url.path).lstrip("/").partition("/")
                if bucket != fake.bucket_name:
                    self._reply(404, b"<Error><Code>NoSuchBucket</Code></Error>")
                elif not key and self.command == "GET":
                    self._list(dict(parse_qsl(url.query, keep_blank_values=True)))
                elif "uploads" in (q := dict(parse_qsl(url.query, keep_blank_values=True))):
                    upload_id = f"u{len(fake.uploads) + 1}"
                    kept = {
                        k.lower(): v
                        for k, v in self.headers.items()
                        if k.lower().startswith(("x-amz-meta-", "content-type", "cache-control"))
                    }
                    fake.uploads[upload_id] = (key, kept, {})
                    xml = f'<InitiateMultipartUploadResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><UploadId>{upload_id}</UploadId>'
                    xml += "</InitiateMultipartUploadResult>"
                    self._reply(200, xml.encode(), {"content-type": "application/xml"})
                elif "uploadId" in q:
                    self._multipart(key, q, body)
                elif self.command == "PUT":
                    meta = {
                        k.lower(): v
                        for k, v in self.headers.items()
                        if k.lower().startswith("x-amz-meta-")
                    }
                    fake.objects[key] = (body, meta)
                    self._reply(200)
                elif key not in fake.objects:
                    self._reply(204 if self.command == "DELETE" else 404)
                elif self.command == "DELETE":
                    del fake.objects[key]
                    self._reply(204)
                else:
                    data, meta = fake.objects[key]
                    self._reply(200, data, {**meta, "content-length": str(len(data))})

            def _multipart(self, key: str, q: dict[str, str], body: bytes) -> None:
                upload = fake.uploads.get(q["uploadId"])
                if upload is None or upload[0] != key:
                    self._reply(404, b"<Error><Code>NoSuchUpload</Code></Error>")
                elif self.command == "PUT":
                    number = int(q["partNumber"])
                    if number in fake.fail_parts:
                        fake.fail_parts.remove(number)
                        self._reply(500, b"<Error><Code>InternalError</Code></Error>")
                        return
                    upload[2][number] = body
                    self._reply(200, headers={"etag": f'"{hashlib.md5(body).hexdigest()}"'})
                elif self.command == "DELETE":
                    del fake.uploads[q["uploadId"]]
                    self._reply(204)
                else:
                    numbers = [
                        int(n) for n in re.findall(r"<PartNumber>(\d+)</PartNumber>", body.decode())
                    ]
                    data = b"".join(upload[2][n] for n in numbers)
                    meta = {k: v for k, v in upload[1].items() if k.startswith("x-amz-meta-")}
                    fake.objects[key] = (data, meta)
                    del fake.uploads[q["uploadId"]]
                    self._reply(200, b"<CompleteMultipartUploadResult/>")

            def _list(self, query: dict[str, str]) -> None:
                prefix = query.get("prefix", "")
                keys = sorted(k for k in fake.objects if k.startswith(prefix))
                start = int(query.get("continuation-token") or 0)
                page = keys[start : start + fake.page_size]
                more = start + fake.page_size < len(keys)
                items = "".join(f"<Contents><Key>{escape(k)}</Key></Contents>" for k in page)
                token = f"<NextContinuationToken>{start + fake.page_size}</NextContinuationToken>"
                xml = (
                    '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                    f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>"
                    f"{items}{token if more else ''}</ListBucketResult>"
                )
                self._reply(200, xml.encode(), {"content-type": "application/xml"})

            do_GET = do_PUT = do_HEAD = do_DELETE = do_POST = _handle

        return Handler
