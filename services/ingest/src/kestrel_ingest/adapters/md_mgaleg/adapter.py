"""Fetch and parse one Maryland bill: its master list record, its page, and its roll calls.

`fetch` reads the bill page and every roll call PDF the page links. A floor tally sheet
(`/votes/house/0062.pdf`) is numbered in sequence and posted once, so a sheet this adapter
already stored is read back from the raw store by its SHA-256 (`known_sheets`, kept in the
cursor) instead of being fetched again: a bill with eight roll calls costs one request when only
its page changed. Committee records (`/votes_comm/`) are fetched every time, because a committee
can post a corrected record under the same name.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from datetime import date
from typing import Any

from kestrel_ingest.adapters.md_mgaleg import endpoints
from kestrel_ingest.adapters.md_mgaleg.history import parse_history, vote_links
from kestrel_ingest.adapters.md_mgaleg.parse import MD, SOURCE, snapshot
from kestrel_ingest.adapters.md_mgaleg.votes import Sheet, parse_committee, parse_floor
from kestrel_ingest.fast.live import get_part
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.snapshot import BillSnapshot


def is_floor_sheet(href: str) -> bool:
    return "/votes/" in href.lower()


class MarylandAdapter:
    name = SOURCE
    jurisdictions = [MD]

    def __init__(
        self,
        client: Any,
        code: str,
        records: Mapping[str, Mapping[str, Any]],
        store: RawStore,
        known_sheets: dict[str, str],
        today: Callable[[], date],
    ) -> None:
        self.client = client
        self.code = code
        self.records = records  # the master list, by bill number
        self.store = store
        self.known_sheets = known_sheets  # floor sheet href -> SHA-256 hex, updated as read
        self.today = today
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self._reused: dict[str, dict[str, bytes]] = {}

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        return []  # the live runner picks the bills

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, number: str) -> RawRef:
        return RawRef(SOURCE, f"{self.code}/{number}", {"number": number})

    def fetch(self, ref: RawRef) -> RawObject:
        number = str(ref.params["number"])
        page = get_part(self.client, "details", endpoints.details(number, self.code))
        parts = [page]
        reused: dict[str, bytes] = {}
        for href in vote_links(parse_history(page.body)):
            sha = self.known_sheets.get(href) if is_floor_sheet(href) else None
            if sha is not None:
                try:
                    body = self.store.get(object_key(SOURCE, bytes.fromhex(sha)))
                except Exception:  # not in this store (a new bucket): fetch it again
                    body = b""
                if body and hashlib.sha256(body).hexdigest() == sha:
                    reused[href] = body
                    continue
            parts.append(get_part(self.client, f"vote:{href}", endpoints.absolute(href)))
        self._reused[ref.key] = reused
        return RawObject(ref, tuple(parts))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        number = str(raw.ref.params["number"])
        record = self.records.get(number)
        if record is None:
            raise LookupError(f"{number} is not in the {self.code} master list")
        rows = parse_history(raw.part("details").body)
        bodies = dict(self._reused.pop(raw.ref.key, {}))
        for part in raw.parts:
            if part.name.startswith("vote:"):
                bodies[part.name[5:]] = part.body
        sheets: dict[str, Sheet] = {}
        for href, body in bodies.items():
            if is_floor_sheet(href):
                sheets[href] = parse_floor(body)
                self.known_sheets[href] = hashlib.sha256(body).hexdigest()
            else:
                sheets[href] = parse_committee(body)
        page = raw.part("details").body
        return [snapshot(self.code, record, rows, sheets, self.today(), page)]
