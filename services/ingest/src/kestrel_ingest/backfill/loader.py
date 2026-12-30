"""Gets a payload for a URL: a fresh fetch (stored first, rule 3) or, offline, the newest
stored copy. Offline mode lets a parser fix re-run without a new crawl."""

from __future__ import annotations

from typing import Any

from kestrel_ingest.backfill.fetch import Fetcher
from kestrel_ingest.backfill.rawstore import RawObject, RawStore, latest_raw, record_raw
from kestrel_ingest.backfill.runs import Run


class Loader:
    def __init__(
        self, conn: Any, store: RawStore, run: Run, source: str, fetcher: Fetcher | None
    ) -> None:
        self.conn = conn
        self.store = store
        self.run = run
        self.source = source
        self.fetcher = fetcher

    def get(self, url: str) -> RawObject | None:
        if self.fetcher is None:
            raw = latest_raw(self.conn, self.store, url)
            if raw is None:
                self.run.error(url, "offline: no stored payload")
            else:
                self.run.counts["reused"] += 1
            return raw
        try:
            resp = self.fetcher.get(url)
        except Exception as err:  # one bad URL must not stop a backfill
            self.run.error(url, f"{type(err).__name__}: {err}")
            return None
        raw = record_raw(
            self.conn,
            self.store,
            self.run.id,
            self.source,
            url,
            resp.body,
            resp.status,
            resp.media_type,
        )
        self.conn.commit()
        self.run.counts["fetched"] += 1
        self.run.counts["fetched_bytes"] += len(resp.body)
        return raw
