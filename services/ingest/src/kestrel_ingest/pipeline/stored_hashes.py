"""The stored content_hash of the bills a run holds, compared in the database (K-1050).

A run that skips a bill whose snapshot hashes the same as the stored one used to read every
stored hash of its source (or session) once a run. Now it sends the keys in hand with the hash
it computed (None when it has none) and the database sends back only the keys whose stored hash
differs, with that hash: for every other key the stored hash is the one sent. Each key is asked
once a run, before the run commits it, so a key's hash is the one stored when the run began,
as the whole-source read gave.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

# The keys whose stored hash (null when none: no row, or a null content_hash) differs from the
# one sent. `like` keeps the old read's filter on the key.
_DIFFERING = (
    "select x.k, b.content_hash from unnest(%s::text[], %s::text[]) x(k, h)"
    " left join core.bill_source_ids b on b.source = %s and b.source_key = x.k"
    " and b.source_key like %s and b.content_hash is not null"
    " where b.content_hash is distinct from decode(x.h, 'hex')"
)


def read_stored(
    conn: Any,
    source: str,
    like: str,
    local: Iterable[tuple[str, bytes | None]],
    hashes: dict[str, bytes],
    asked: set[str],
) -> None:
    """Add to `hashes` the stored content_hash of each key in `local` (key, the hash in hand)
    not yet in `asked`, in one statement; a key with none stored is left out. A key with no hash
    in hand is not asked (and stays unasked): with nothing to compare, the run sends it to the
    committer whatever is stored. Commits."""
    todo = [(k, h) for k, h in local if k not in asked and h is not None]
    if not todo:
        return
    cur = conn.cursor()
    cur.execute(
        _DIFFERING,
        ([k for k, _ in todo], [h.hex() for _, h in todo if h is not None], source, like),
    )
    differ = {str(k): None if h is None else bytes(h) for k, h in cur.fetchall()}
    conn.commit()
    for k, h in todo:
        stored = differ[k] if k in differ else h
        if stored is not None:
            hashes[k] = stored
        asked.add(k)
