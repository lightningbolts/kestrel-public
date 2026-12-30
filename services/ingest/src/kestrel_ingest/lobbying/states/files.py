"""A whole file read with a conditional GET: skipped on 304, and (by its digest) when the same
bytes come back under a new date."""

from __future__ import annotations

from typing import Any

from kestrel_ingest.lobbying.states.base import Fetched, Fetcher


def read(
    fetch: Fetcher, url: str, last: dict[str, Any], *, ok: tuple[int, ...] = (200,)
) -> Fetched:
    return fetch.get(url, etag=last.get("etag"), last_modified=last.get("modified"), ok=ok)


def validators(got: Fetched) -> dict[str, str]:
    out = {"etag": got.etag, "modified": got.last_modified}
    return {k: v for k, v in out.items() if v}
