"""The raw store: content-addressed keys, and the R2 request signature (AWS SigV4)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from kestrel_ingest.pipeline.raw_store import LocalRawStore, object_key, sigv4_headers


def test_aws_documented_signature() -> None:
    # The "GET Object" example in the AWS S3 Signature Version 4 documentation.
    headers = sigv4_headers(
        "GET",
        "examplebucket.s3.amazonaws.com",
        "/test.txt",
        {"Range": "bytes=0-9"},
        hashlib.sha256(b"").hexdigest(),
        "AKIAIOSFODNN7EXAMPLE",
        "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        "us-east-1",
        datetime(2013, 5, 24, tzinfo=UTC),
    )
    assert headers["authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )


def test_local_store_is_content_addressed(tmp_path: Path) -> None:
    store = LocalRawStore(tmp_path)
    body = b"<ArrayOfLegislation/>"
    key = object_key("wa-wslws", hashlib.sha256(body).digest())
    assert key.startswith("raw/wa-wslws/") and key.endswith(hashlib.sha256(body).hexdigest())
    store.put(key, body, "text/xml")
    store.put(key, body, "text/xml")  # a second put of the same payload is harmless
    assert store.get(key) == body
