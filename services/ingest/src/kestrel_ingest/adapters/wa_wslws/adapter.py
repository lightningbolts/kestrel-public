"""The Washington fast adapter (spec section 5) behind the SourceAdapter interface.

changed_since lists bills from two feeds: status changes since the cursor date, and bills
introduced since it. The feed payloads go to the raw sink before they are read (AGENTS.md
rule 3). fetch downloads six payloads per bill, and parse turns them into one BillSnapshot.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.wa_wslws import endpoints
from kestrel_ingest.adapters.wa_wslws.parse import (
    SOURCE,
    TZ,
    NotABill,
    current_biennium,
    parse_bill,
)
from kestrel_ingest.fast.live import Fetcher, FetchFailed
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.snapshot import BillSnapshot

_NS = {"w": endpoints.NS}
_NUMBER = re.compile(r"(\d{4})$")


__all__ = ["Fetcher", "FetchFailed", "WashingtonAdapter", "bill_number"]


def bill_number(bill_id: str) -> int | None:
    """4-digit bill number from a BillId ('E2SSB 5001' -> 5001). None for an initiative
    ('HI IL26-001'), which K-05 does not store (decision 0003)."""
    if " IL" in bill_id or " I-" in bill_id:
        return None
    m = _NUMBER.search(bill_id.strip())
    return int(m[1]) if m else None


class WashingtonAdapter:
    name = SOURCE
    jurisdictions = [WA]

    def __init__(
        self,
        client: Fetcher,
        biennium: str | None = None,
        *,
        today: Callable[[], date] | None = None,
        raw_sink: Callable[[RawObject], None] | None = None,
    ) -> None:
        self.client = client
        self.today = today or (lambda: datetime.now(ZoneInfo(TZ)).date())
        # The current biennium unless one is given (K-685): never a fixed one.
        self.biennium = biennium or current_biennium(self.today())
        self.raw_sink = raw_sink
        self.skipped: list[str] = []
        self._next = Cursor()

    def _get(self, name: str, url: str) -> RawPart:
        resp = self.client.get(url)
        if resp.status != 200:
            raise FetchFailed(f"{url}: HTTP {resp.status}")
        return RawPart(name, url, datetime.now(UTC), resp.status, resp.media_type, resp.body)

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]:
        """Every bill with a status change or an introduction on or after the cursor date.

        The cursor is {"through": "YYYY-MM-DD"}, the last day fully read. The next run reads
        that day again, because a day's actions can arrive after a run has read it."""
        today = self.today()
        through = cursor.value.get("through")
        begin = date.fromisoformat(through) if through else today - timedelta(days=1)
        parts = (
            self._get(
                "status_changes", endpoints.status_changes_by_date(self.biennium, begin, today)
            ),
            self._get("introduced", endpoints.introduced_since(begin)),
        )
        feed = RawObject(RawRef(SOURCE, f"{self.biennium}/feed/{begin}", {}), parts)
        if self.raw_sink is not None:
            self.raw_sink(feed)
        numbers: set[int] = set()
        for part, path in (
            (parts[0], "w:LegislativeStatus/w:BillId"),
            (parts[1], "w:Legislation/w:BillId"),
        ):
            for el in ET.fromstring(part.body).findall(path, _NS):
                bill_id = (el.text or "").strip()
                number = bill_number(bill_id)
                if number is None:
                    self.skipped.append(bill_id)
                else:
                    numbers.add(number)
        self._next = Cursor({"through": today.isoformat()})
        for number in sorted(numbers):
            yield self.ref(number)

    def next_cursor(self) -> Cursor:
        """The cursor to save once every ref from changed_since has been committed."""
        return self._next

    def ref(self, number: int) -> RawRef:
        return RawRef(
            SOURCE, f"{self.biennium}/{number}", {"biennium": self.biennium, "number": number}
        )

    def fetch(self, ref: RawRef) -> RawObject:
        biennium, number = ref.params["biennium"], int(ref.params["number"])
        leg = self._get("legislation", endpoints.legislation(biennium, number))
        first = ET.fromstring(leg.body).find("w:Legislation/w:BillId", _NS)
        if first is None or not first.text:
            raise FetchFailed(f"no legislation for {ref.key}")
        # Sponsors hang off the original bill id without a version prefix: 'HB 1710'.
        original = (
            re.sub(r"^\d?E?\d?S?(?=[HS])", "", first.text)
            if number < endpoints.APPOINTMENT_FLOOR
            else first.text
        )
        parts = [
            leg,
            self._get("sponsors", endpoints.sponsors(biennium, original)),
            self._get("rollcalls", endpoints.roll_calls(biennium, number)),
            self._get("hearings", endpoints.hearings(biennium, number)),
        ]
        if number < endpoints.APPOINTMENT_FLOOR:  # appointments have no bill documents
            parts.append(self._get("documents", endpoints.documents(biennium, number)))
        start = date(int(biennium[:4]), 1, 1)
        parts.append(
            self._get(
                "history",
                endpoints.status_changes(biennium, number, start, date(start.year + 1, 12, 31)),
            )
        )
        return RawObject(ref, tuple(parts))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        try:
            return [parse_bill({p.name: p.body for p in raw.parts}, raw.ref.params["biennium"])]
        except NotABill as e:
            self.skipped.append(str(e))
            return []
