"""When a state vote adapter relinks its stored casts (decision 0139).

A vote adapter's relink reads every stored cast of its source that has no person and links
the ones its roster can now name. The roster is the only input that can change the answer, so
the relink runs only when the roster differs from the one the last finished relink used. The
roster's fingerprint is kept in its own cursor row, `<adapter>:relink`, so each adapter's own
cursor keeps its shape.

A relink that fails (for example on a statement timeout) is an error on the run, not the end
of it: the votes the run read are already committed. The fingerprint is not saved, so the
next run tries again.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

# A relink scans the source's unlinked casts; give it longer than the role's default.
RELINK_TIMEOUT = "10min"


def fingerprint(roster: Mapping[Any, Iterable[Any]] | Iterable[Any]) -> str:
    """A stable hash of a roster: a list of members, or a mapping of key to seats."""
    if isinstance(roster, Mapping):
        rows = [repr((repr(k), sorted(repr(s) for s in v))) for k, v in roster.items()]
    else:
        rows = [repr(m) for m in roster]
    return hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()


def relink_if_changed(
    conn: Any,
    adapter: str,
    jurisdiction_id: str,
    roster_print: str,
    counts: Any,
    errors: list[dict[str, str]],
    relink: Callable[[], int],
) -> None:
    """Run `relink` when the roster changed since the last finished relink. Adds
    `casts_relinked` (or `relink_skipped`) to the run's counts, and an error on failure."""
    key = f"{adapter}:relink"
    if load_cursor(conn, key, jurisdiction_id).value.get("roster") == roster_print:
        counts["relink_skipped"] += 1
        return
    try:
        conn.cursor().execute(f"set local statement_timeout = '{RELINK_TIMEOUT}'")
        counts["casts_relinked"] += relink()
    except Exception as e:
        conn.rollback()
        errors.append({"ref": "relink", "error": f"{type(e).__name__}: {e}"})
        return
    save_cursor(conn, key, jurisdiction_id, Cursor({"roster": roster_print}))
