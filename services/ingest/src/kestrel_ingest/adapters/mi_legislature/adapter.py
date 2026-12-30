"""The Michigan fast adapter behind the SourceAdapter interface (K-111).

`fetch` makes the four LITWebServices calls for one bill and reads its bill page (K-478);
`parse` turns them into one BillSnapshot. The live runner (`live.py`) decides which bills to
fetch, so `changed_since` lists
none: the change feed is read there, stored raw before it is parsed (rule 3).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from kestrel_ingest.adapters.mi_legislature.fiscal import page_url
from kestrel_ingest.adapters.mi_legislature.parse import (
    MI,
    OPS,
    SOURCE,
    BillName,
    NotABill,
    parse_bill,
    service_url,
)
from kestrel_ingest.fast.live import Fetcher, get_part
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.snapshot import BillSnapshot


def ref_of(name: BillName) -> RawRef:
    return RawRef(
        SOURCE,
        name.object_name,
        {"year": name.year, "type": name.bill_type, "number": name.number},
    )


def name_of(ref: RawRef) -> BillName:
    p = ref.params
    return BillName(int(p["year"]), str(p["type"]), int(p["number"]))


class MichiganAdapter:
    name = SOURCE
    jurisdictions = [MI]

    def __init__(self, client: Fetcher) -> None:
        self.client = client
        self.skipped: list[str] = []
        self.raw_sink: Callable[[RawObject], None] | None = None  # set by run_refs

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]:
        return iter(())

    def next_cursor(self) -> Cursor:
        return Cursor()

    def fetch(self, ref: RawRef) -> RawObject:
        name = name_of(ref)
        calls = tuple(get_part(self.client, p, service_url(op, name)) for p, op in OPS.items())
        # The bill page, for the fiscal agencies' analyses it lists (K-478, decision 0530).
        return RawObject(ref, (*calls, get_part(self.client, "page", page_url(name))))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        try:
            return [parse_bill({p.name: p.body for p in raw.parts}, name_of(raw.ref))]
        except NotABill as e:
            self.skipped.append(str(e))
            return []
