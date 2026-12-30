"""Fetch and parse one Colorado measure (K-122): its bill page, then every vote page it links.

A bill costs one request for its page plus one per roll call it links (floor votes on the
Votes tab, committee votes on the Committees tab) that is not already stored. A vote page the
raw store already holds from a recent fetch (`stored`, decision 0341) is read back from there
instead of the site: a posted roll call does not change, and a late bill links 20 of them.
Every page fetched is a part of the bill's raw object, stored before any parsing (rule 3); a
page read back was stored when it was fetched, so it is kept out of the raw object.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from kestrel_ingest.adapters.co_leg.parse import (
    CO,
    SOURCE,
    bill_links,
    parse_bill,
    parse_bill_id,
    parse_committee_vote,
    parse_floor_vote,
    vote_source_key,
)
from kestrel_ingest.fast.live import Fetcher, get_part
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.snapshot import BillSnapshot, VoteSnap

# Vote page URLs -> the bodies the raw store holds for them (the ones it has).
Stored = Callable[[list[str]], dict[str, bytes]]


class ColoradoAdapter:
    name = SOURCE
    jurisdictions = [CO]

    def __init__(self, client: Fetcher, today: date, stored: Stored | None = None) -> None:
        self.client = client
        self.today = today
        self.stored = stored
        self.raw_sink: Callable[[RawObject], Any] | None = None
        self.skipped: list[str] = []
        self.reused = 0  # vote pages read back from the raw store
        self._whole: dict[str, RawObject] = {}  # per ref, every part, read back or fetched

    def changed_since(self, cursor: Cursor) -> list[RawRef]:  # the live runner lists changes
        return []

    def next_cursor(self) -> Cursor:  # the live runner saves its own cursor
        return Cursor()

    def ref(self, bill_id: str) -> RawRef:
        return RawRef(SOURCE, parse_bill_id(bill_id).raw, {})

    def fetch(self, ref: RawRef) -> RawObject:
        bill = parse_bill_id(ref.key)
        page = get_part(self.client, "bill", bill.url)
        links = bill_links(page.body)
        if links.bill_id != bill:
            raise ValueError(f"{bill.url} shows {links.bill_id.raw}")
        named = [(f"floor:{u.rsplit('/', 1)[1]}", u) for u in links.floor_votes] + [
            (f"committee:{u.rsplit('/', 1)[1]}", u) for u in links.committee_votes
        ]
        held = self.stored([u for _, u in named]) if self.stored and named else {}
        fetched: list[RawPart] = [page]
        whole: list[RawPart] = [page]
        for name, url in named:
            if url in held:
                self.reused += 1
                whole.append(RawPart(name, url, page.fetched_at, 200, "text/html", held[url]))
                continue
            part = get_part(self.client, name, url)
            fetched.append(part)
            whole.append(part)
        self._whole[ref.key] = RawObject(ref, tuple(whole))
        return RawObject(ref, tuple(fetched))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        whole = self._whole.pop(raw.ref.key, raw)
        return [snapshot(whole, self.today, self.skipped)]


def snapshot(raw: RawObject, today: date, skipped: list[str] | None = None) -> BillSnapshot:
    """The bill from its raw object. A vote page that cannot be read fails only that vote
    (K-254): it is left out, named in `skipped`, and its stored vote, if any, is kept as it
    is (`votes_unread`). Only the bill page itself can fail the bill."""
    page = raw.part("bill")
    bill_type = bill_links(page.body).bill_id.bill_type
    votes: dict[str, VoteSnap] = {}
    unread: list[str] = []
    for part in raw.parts[1:]:
        try:
            if part.name.startswith("floor:"):
                vote: VoteSnap | None = parse_floor_vote(part.body, part.url, bill_type)
            elif part.name.startswith("committee:"):
                vote, _ = parse_committee_vote(part.body, part.url)
            else:
                raise ValueError(f"unknown part {part.name}")
        except (ValueError, KeyError) as e:  # ShapeChanged, a date or summary cell not read
            key = vote_source_key(part.url)
            if key is not None:
                unread.append(key)
            if skipped is not None:
                skipped.append(f"{raw.ref.key} {part.url}: {type(e).__name__}: {e}")
            continue
        if vote is not None:
            votes[vote.source_key] = vote
    snap = parse_bill(page.body, tuple(votes.values()), today)
    if unread:
        snap = snap.model_copy(update={"votes_unread": tuple(k for k in unread if k not in votes)})
    return snap
