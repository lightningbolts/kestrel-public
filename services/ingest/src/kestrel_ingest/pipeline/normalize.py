"""Step 3: normalize a snapshot and compute its hashes (spec section 5)."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from kestrel_ingest.committee_kinds import kind_for
from kestrel_ingest.snapshot import BillSnapshot


def clean(text: str) -> str:
    """Trim and collapse runs of whitespace."""
    return " ".join(text.split())


def _clean_value(value: Any) -> Any:
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, dict):
        return {k: _clean_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean_value(v) for v in value]
    return value


def normalize(snap: BillSnapshot) -> BillSnapshot:
    """Trim every string and sort every list whose order the source does not define.

    Actions keep the source's order within a day (it is the legislative order); they are only
    stably sorted by date. Sponsors sort by ordinal, versions by date then key, votes by date
    then key, casts by name, hearings by start then key, committees and extra source keys by
    key, and subjects and classifications alphabetically.
    """
    data = _clean_value(snap.model_dump(mode="python"))
    data["subjects"] = sorted(set(data["subjects"]))
    data["classification"] = sorted(set(data["classification"]))
    data["actions"] = sorted(data["actions"], key=lambda a: a["acted_on"])
    for action in data["actions"]:
        action["classification"] = sorted(set(action["classification"]))
    data["sponsors"] = sorted(data["sponsors"], key=lambda s: (s["ordinal"], s["name_raw"]))
    data["versions"] = sorted(
        data["versions"], key=lambda v: (v["version_date"] or date.min, v["source_version_key"])
    )
    for vote, original in zip(data["votes"], snap.votes, strict=True):
        vote["casts"] = sorted(vote["casts"], key=lambda c: (c["name_raw"], c["position"]))
        # Linking hints are excluded from the hash. Restore them before sorting by source key.
        if original.committee_ref:
            vote["committee_ref"] = clean(original.committee_ref)
        # Carry excluded order metadata through the same stable sort as its own vote (K-860).
        vote["day_seq"] = original.day_seq
    data["votes"] = sorted(data["votes"], key=lambda v: (v["voted_on"], v["source_key"]))
    data["hearings"] = sorted(data["hearings"], key=lambda h: (h["starts_at"], h["source_key"]))
    data["committees"] = sorted(data["committees"], key=lambda c: c["source_key"])
    # Each committee carries the kind commit.write_committees will store (decision 0264), so a
    # snapshot built from stored committee rows hashes the same as the one that stored them.
    kinds: dict[str, str] = {}
    for c in sorted(data["committees"], key=lambda c: c["parent_source_key"] is not None):
        parent = kinds.get(c["parent_source_key"] or "")
        c["kind"] = kind_for(data["jurisdiction_id"], c["name"], c["kind"], parent)
        kinds[c["source_key"]] = c["kind"]
    data["other_source_keys"] = sorted(set(data["other_source_keys"]) - {data["source_key"]})
    if data.get("related_bills"):  # left out of the dump when empty (decision 0381)
        unique = {json.dumps(r, sort_keys=True, default=str): r for r in data["related_bills"]}
        data["related_bills"] = sorted(
            unique.values(),
            key=lambda r: (r["kind"], r["identifier"], r["session_identifier"] or ""),
        )
    if data.get("fiscal_links"):  # left out of the dump when empty (decision 0517)
        unique_links = {(f["source"], f["source_key"]): f for f in data["fiscal_links"]}
        data["fiscal_links"] = [unique_links[k] for k in sorted(unique_links)]
    out = BillSnapshot.model_validate(data)
    # count_failed is excluded from the dump (and the hash) too: without it, a vote whose casts
    # were dropped would pass as one with nothing to compare, and its alerts would not wait for
    # review (spec section 15). Carried over by vote source_key.
    failed = {v.source_key for v in snap.votes if v.count_failed}
    if failed:
        votes = tuple(
            v.model_copy(update={"count_failed": True}) if v.source_key in failed else v
            for v in out.votes
        )
        out = out.model_copy(update={"votes": votes})
    if snap.votes_unread:  # excluded from the dump (and the hash), so carried over by hand
        out = out.model_copy(update={"votes_unread": tuple(sorted(set(snap.votes_unread)))})
    return out


def canonical_json(model: Any) -> bytes:
    """Sorted keys, no spaces, UTF-8: the same model always gives the same bytes."""
    payload = model.model_dump(mode="json")
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def content_hash(snap: BillSnapshot) -> bytes:
    """SHA-256 of the normalized snapshot's canonical JSON. Fetch metadata is never in a
    snapshot, so it never reaches the hash."""
    return hashlib.sha256(canonical_json(snap)).digest()


def action_hash(acted_on: date, chamber_id: str | None, description: str) -> bytes:
    """AGENTS.md rule 8: SHA-256 of the date, the chamber, and the description in lower case
    with spaces collapsed. The source's ordinal stays out. Fields are joined with a newline."""
    text = "\n".join([acted_on.isoformat(), chamber_id or "", clean(description).lower()])
    return hashlib.sha256(text.encode()).digest()
