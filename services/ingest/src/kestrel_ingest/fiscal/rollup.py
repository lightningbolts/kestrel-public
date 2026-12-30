"""The fiscal roll-up (spec section 18, B5; K-66, decision 0248).

Total cost by biennium, fund, and agency over a set of bills, from `core.fiscal_notes`, as
precomputed lines the web app reads without summing anything (AGENTS.md rule 25):

* For a whole session: `core.fiscal_rollups`, one row per line, rewritten by
  `write_sessions()` after each fiscal note read (`python -m kestrel_ingest.fiscal.live` calls it)
  or by `python -m kestrel_ingest.fiscal.rollup`. Only this package writes it (rule 2).
* For a workspace, each list, and each client: the `fiscal` panel of `app.ws_panels`, which the
  insights job writes with the same lines (`kestrel_ingest.insights.compute`).

Which notes count. Per bill, one package: the newest (by publish date, then package id) that OFM
still lists and that costs a bill version, not an amendment or a proposed substitute. Older
packages are earlier estimates of the same thing, and amendments may never pass, so adding them
would count one cost several times.

Lines. `total`, `fund`, and `agency` lines carry an amount per biennium, summed over parsed notes
with an estimated cost or no fiscal impact. A note that did not parse (`needs_review`, `failed`),
and a package with no notes that is pending or failed, is a `not_parsed` line: counted on its own,
never as zero. A parsed note whose cost is indeterminate is an `indeterminate` line, with no
amount. `no_impact` counts parsed notes that report none. `no_note` counts Washington bills with
no counted package, and `outside` bills of legislatures whose notes Kestrel does not read. Since
K-224 (decision 0301) the counted legislatures are Washington and the tier A states in
`COVERED`, whose notes count the same way; their years are fiscal years ('FY 2026'). Every
line carries the notes behind it (`"<packageId>:<page>"`, or `"<packageId>"` for a package with
no notes) and its bills, so each figure links to its notes.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

WA = "ocd-jurisdiction/country:us/state:wa/government"
# The legislatures whose fiscal notes Kestrel reads (decision 0301).
COVERED = frozenset(
    f"ocd-jurisdiction/country:us/state:{s}/government" for s in ("wa", "tx", "ut", "wy", "me")
)
ADAPTER = "wa-ofm-fiscal-notes"
LINES = (
    "total",
    "fund",
    "agency",
    "not_parsed",
    "indeterminate",
    "no_impact",
    "no_note",
    "outside",
)


@dataclass(frozen=True)
class Note:
    package_id: int
    page: int | None
    agency: str
    amounts: dict[str, dict[str, int]]
    parse_status: str  # parsed, needs_review, failed
    impact: str | None  # none, indeterminate, estimated

    @property
    def ref(self) -> str:
        return f"{self.package_id}:{self.page}" if self.page is not None else str(self.package_id)


@dataclass(frozen=True)
class Package:
    package_id: int
    parse_status: str  # pending, parsed, needs_review, failed


@dataclass(frozen=True)
class BillFiscal:
    bill_id: str
    covered: bool  # Kestrel reads this legislature's fiscal notes
    package: Package | None = None
    notes: tuple[Note, ...] = ()


@dataclass
class Line:
    line: str
    biennium: str = ""
    label: str = ""
    amount: int | None = None
    notes: list[str] = field(default_factory=list)
    bill_ids: list[str] = field(default_factory=list)

    def add(self, bill_id: str, ref: str | None, amount: int | None = None) -> None:
        if ref is not None and ref not in self.notes:
            self.notes.append(ref)
        if bill_id not in self.bill_ids:
            self.bill_ids.append(bill_id)
        if amount is not None:
            self.amount = (self.amount or 0) + amount

    def as_row(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "biennium": self.biennium,
            "label": self.label,
            "amount": self.amount,
            "notes": sorted(self.notes, key=_ref_key),
            "bill_ids": sorted(self.bill_ids),
        }


def _ref_key(ref: str) -> tuple[int, int]:
    pkg, _, page = ref.partition(":")
    return int(pkg), int(page) if page else -1


def _counted(note: Note) -> bool:
    """A parsed note whose amounts belong in the totals: an estimated cost or no impact."""
    if note.parse_status != "parsed":
        return False
    if note.impact is None:
        return True
    return note.impact in ("estimated", "none")


def roll_up(bills: Iterable[BillFiscal]) -> list[dict[str, Any]]:
    """The roll-up lines for a set of bills, each bill counted once. Pure."""
    lines: dict[tuple[str, str, str], Line] = {}

    def line(kind: str, biennium: str = "", label: str = "") -> Line:
        key = (kind, biennium, label)
        if key not in lines:
            lines[key] = Line(kind, biennium, label)
        return lines[key]

    seen: set[str] = set()
    for b in bills:
        if b.bill_id in seen:
            continue
        seen.add(b.bill_id)
        if not b.covered:
            line("outside").add(b.bill_id, None)
            continue
        if b.package is None:
            line("no_note").add(b.bill_id, None)
            continue
        if not b.notes:
            # Pending, failed, or a package that held no agency note: not parsed, never zero.
            line("not_parsed").add(b.bill_id, str(b.package.package_id))
            continue
        for n in b.notes:
            if n.parse_status != "parsed":
                line("not_parsed").add(b.bill_id, n.ref)
                continue
            if n.impact == "indeterminate":
                line("indeterminate").add(b.bill_id, n.ref)
                continue
            if not _counted(n):
                continue
            has_cost = any(v for accounts in n.amounts.values() for v in accounts.values())
            if n.impact == "none" or (n.impact is None and not has_cost):
                line("no_impact").add(b.bill_id, n.ref)
            for biennium, accounts in n.amounts.items():
                for account, amount in accounts.items():
                    fund = " ".join(account.split())
                    line("total", biennium).add(b.bill_id, n.ref, int(amount))
                    line("fund", biennium, fund).add(b.bill_id, n.ref, int(amount))
                    line("agency", biennium, n.agency).add(b.bill_id, n.ref, int(amount))

    order = {k: i for i, k in enumerate(LINES)}
    out = sorted(
        lines.values(),
        key=lambda x: (x.biennium == "", x.biennium, order[x.line], -abs(x.amount or 0), x.label),
    )
    return [x.as_row() for x in out]


# The counted package per bill (see the module docstring).
COUNTED_SQL = (
    "select distinct on (p.bill_id) p.bill_id, p.package_id, p.parse_status"
    " from core.fiscal_note_packages p"
    " where p.removed_at is null and not p.proposed and p.amendment is null"
    " and p.bill_id = any(%s::uuid[])"
    " order by p.bill_id, p.published_on desc nulls last, p.package_id desc"
)


def _json(v: Any) -> Any:
    return json.loads(v) if isinstance(v, str) else v


def load(cur: Any, bill_ids: Iterable[str]) -> list[BillFiscal]:
    """Each bill's counted package and its notes."""
    ids = sorted(set(bill_ids))
    if not ids:
        return []
    cur.execute("select id, jurisdiction_id from core.bills where id = any(%s::uuid[])", (ids,))
    covered = {str(i): j in COVERED for i, j in cur.fetchall()}
    cur.execute(COUNTED_SQL, (ids,))
    packages = {str(b): Package(int(p), s) for b, p, s in cur.fetchall()}
    notes: dict[int, list[Note]] = defaultdict(list)
    if packages:
        cur.execute(
            "select package_id, page, agency, amounts, parse_status, impact from core.fiscal_notes"
            " where package_id = any(%s::int[]) order by package_id, page nulls last, agency",
            ([p.package_id for p in packages.values()],),
        )
        for pkg, page, agency, amounts, status, impact in cur.fetchall():
            notes[int(pkg)].append(
                Note(int(pkg), page, agency, _json(amounts) or {}, status, impact)
            )
    return [
        BillFiscal(
            b,
            covered.get(b, False),
            packages.get(b),
            tuple(notes[packages[b].package_id]) if b in packages else (),
        )
        for b in ids
        if b in covered
    ]


ADAPTERS = (
    ADAPTER,
    "tx-lbb-fiscal-notes",
    "ut-lfa-fiscal-notes",
    "wy-lso-fiscal-notes",
    "me-ofpr-fiscal-notes",
)


def sources(cur: Any) -> list[dict[str, Any]]:
    """Each fiscal note adapter as of its newest finished read, for a panel's source line."""
    cur.execute(
        "select adapter, max(finished_at) from ingest.runs where adapter = any(%s::text[])"
        " and status = 'succeeded' group by adapter",
        (list(ADAPTERS),),
    )
    at = dict(cur.fetchall())
    return [{"adapter": a, "as_of": at[a].isoformat()} for a in ADAPTERS if at.get(a)]


def _stored(cur: Any, session: str) -> list[dict[str, Any]]:
    cur.execute(
        "select line, biennium, label, amount, notes, bill_ids from core.fiscal_rollups"
        " where session_id = %s",
        (session,),
    )
    return [
        {
            "line": line,
            "biennium": biennium,
            "label": label,
            "amount": None if amount is None else int(amount),
            "notes": sorted(notes or [], key=_ref_key),
            "bill_ids": sorted(str(b) for b in bill_ids or []),
        }
        for line, biennium, label, amount, notes, bill_ids in cur.fetchall()
    ]


def _key(r: dict[str, Any]) -> tuple[str, str, str]:
    return r["line"], r["biennium"], r["label"]


def replace_bill(cur: Any, old: Any, new: Any) -> None:
    """Name `new` wherever a stored line names `old`: the carried-over bill merge (decision 0389)
    deletes `old`, and the line stays right until the next `write_sessions()`."""
    cur.execute(
        "update core.fiscal_rollups set bill_ids = array(select distinct x from"
        " unnest(array_replace(bill_ids, %s::uuid, %s::uuid)) x) where %s::uuid = any(bill_ids)",
        (old, new, old),
    )


def write_sessions(conn: Any, now: datetime | None = None) -> int:
    """Rewrite `core.fiscal_rollups` for every session with a fiscal note package. A session whose
    lines come out the same is left as it is, so a read that changed nothing writes nothing (the
    intent of rule 4). Commits. Returns the number of lines written."""
    now = now or datetime.now(UTC)
    cur = conn.cursor()
    cur.execute(
        "select distinct b.session_id from core.fiscal_note_packages p"
        " join core.bills b on b.id = p.bill_id order by 1"
    )
    sessions = [str(r[0]) for r in cur.fetchall()]
    written = 0
    cur.execute("delete from core.fiscal_rollups where not (session_id = any(%s::uuid[]))",
                (sessions,))  # fmt: skip
    for session in sessions:
        cur.execute(
            "select id from core.bills where session_id = %s and removed_at is null", (session,)
        )
        rows = roll_up(load(cur, [str(r[0]) for r in cur.fetchall()]))
        if sorted(rows, key=_key) == sorted(_stored(cur, session), key=_key):
            continue
        cur.execute("delete from core.fiscal_rollups where session_id = %s", (session,))
        for r in rows:
            cur.execute(
                "insert into core.fiscal_rollups (session_id, line, biennium, label, amount,"
                " note_count, bill_count, notes, bill_ids, computed_at)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s::text[], %s::uuid[], %s)",
                (session, r["line"], r["biennium"], r["label"], r["amount"], len(r["notes"]),
                 len(r["bill_ids"]), r["notes"], r["bill_ids"], now),
            )  # fmt: skip
            written += 1
    conn.commit()
    return written


def main() -> int:
    from kestrel_ingest.backfill.db import connect

    conn = connect()
    try:
        n = write_sessions(conn)
    finally:
        conn.close()
    print(f"fiscal_rollup_lines={n}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
