"""Read one Delaware bill and its substitutes from the site (K-143, decision 0186).

The change lists name a legislation id: a bill, a substitute, or an amendment. `fetch_family`
reads that id's page, walks the "View Parent Bill" links up to the bill itself, then every "View
Substitute" link down. It reads the bill's actions (its history holds its substitutes' actions
too), each member's roll calls, and the members' votes on each roll call. Every payload is a part
of one RawObject, stored raw before it is parsed (rule 3).
"""

from __future__ import annotations

from typing import Any

from kestrel_ingest.adapters.de_legis.parse import (
    FORM_TYPE,
    KENDO_FORM,
    SOURCE,
    actions_url,
    bill_url,
    parse_bill_page,
    parse_votes,
    roll_url,
    votes_url,
)
from kestrel_ingest.fast.live import FetchFailed, get_part, part_of
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef

MAX_PAGES = 8  # a bill, an amendment, and a few substitutes; more is a loop in the links


def post_part(client: Any, name: str, url: str) -> RawPart:
    """A Kendo grid read: a POST of the empty form, the query in the URL."""
    resp = client.post(url, KENDO_FORM, FORM_TYPE)
    if resp.status != 200:
        raise FetchFailed(f"{url}: HTTP {resp.status}")
    return part_of(name, resp)


def fetch_family(client: Any, ref: RawRef) -> RawObject:
    """`ref.params['id']` is any member of the family (the bill itself when the cursor knows
    it, which saves the walk up)."""
    parts: list[RawPart] = []
    pages: dict[int, Any] = {}

    def read(legislation_id: int) -> Any:
        part = get_part(client, f"page/{legislation_id}", bill_url(legislation_id))
        parts.append(part)
        page = parse_bill_page(legislation_id, part.body)
        pages[legislation_id] = page
        return page

    page = read(int(ref.params["id"]))
    while page.parent_ids and len(pages) < MAX_PAGES:
        parent = page.parent_ids[0]
        if parent in pages:
            break
        page = read(parent)
    todo = [s for p in list(pages.values()) for s in p.substitute_ids if s not in pages]
    while todo and len(pages) < MAX_PAGES:
        sid = todo.pop(0)
        if sid in pages:
            continue
        sub = read(sid)
        todo += [s for s in sub.substitute_ids if s not in pages]
    for lid, p in sorted(pages.items()):
        if p.is_amendment:
            continue
        if not p.parent_ids:  # the bill's history holds its substitutes' actions too
            parts.append(post_part(client, f"actions/{lid}", actions_url(lid)))
        votes = post_part(client, f"votes/{lid}", votes_url(lid))
        parts.append(votes)
        for roll in parse_votes(votes.body):
            name = f"roll/{roll.roll_call_id}"
            if not any(p.name == name for p in parts):
                parts.append(post_part(client, name, roll_url(roll.roll_call_id)))
    return RawObject(RawRef(SOURCE, ref.key, ref.params), tuple(parts))


def family_ids(raw: RawObject) -> list[int]:
    """Every legislation id whose page the family read."""
    return [int(p.name.split("/", 1)[1]) for p in raw.parts if p.name.startswith("page/")]
