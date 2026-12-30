"""The coverage grid (K-175, decision 0265).

    python -m kestrel_ingest.coverage                   # the nightly run (cron, infra/cron/crontab)
    python -m kestrel_ingest.coverage --audit           # read-only: print the grid, write nothing
    python -m kestrel_ingest.coverage --audit-sql 2026-11-27   # the query, for an SQL editor
    python -m kestrel_ingest.coverage --vote-audit-sql        # committee votes on the floor
    python -m kestrel_ingest.coverage --from-json rows.json    # the grid from its rows

* Connects as kestrel_ingest (KESTREL_INGEST_DATABASE_URL; locally the kestrel_ingest role on
  KESTREL_DB_NAME). --audit runs in a read-only transaction, so it is safe against production.
* Alerts go to the health channels (HEALTH_NTFY_URL, HEALTH_DISCORD_WEBHOOK_URL,
  HEALTH_ALERT_EMAIL_TO); outside production every email goes to Resend's test inbox.
* COVERAGE_PAGE_URL, else APP_URL + /coverage (K-176), is the link in each notice.

Exits 1 when a notice could not be sent; the next run sends it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import UTC, date, datetime

from kestrel_ingest.coverage.job import Cell, abbr_of, evaluate, measure, run
from kestrel_ingest.coverage.measures import query
from kestrel_ingest.coverage.vote_audit import AUDIT
from kestrel_ingest.health.__main__ import _url
from kestrel_ingest.health.notify import channels_from_env

DATA = (
    "bills", "versions_text", "actions", "sponsors_linked", "roll_calls", "casts_linked",
    "committees", "committees_with_members", "seats_sitting", "district_seats",
    "days_since_vote",
)  # fmt: skip
SHORT = {
    "bills": "bills", "versions_text": "text", "actions": "actions", "sponsors_linked": "spons",
    "roll_calls": "rolls", "casts_linked": "casts", "committees": "cmtes",
    "committees_with_members": "cmte mbrs", "seats_sitting": "sitting/seats",
    "district_seats": "dist seats", "days_since_vote": "days vote",
}  # fmt: skip


def page_url() -> str:
    explicit = os.environ.get("COVERAGE_PAGE_URL", "").strip()
    if explicit:
        return explicit
    app = os.environ.get("APP_URL", "").strip().rstrip("/")
    return f"{app}/coverage" if app else ""


def _fmt(c: Cell) -> str:
    v = c.value
    if c.measure == "seats_sitting":
        s = f"{_n(v)}/{_n(c.expected)}"
    elif c.measure in (
        "versions_text",
        "actions",
        "sponsors_linked",
        "casts_linked",
        "committees_with_members",
    ):
        s = "-" if v is None else f"{100 * v:.0f}%"
    else:
        s = _n(v)
    return s + {"ok": "", "gap": " g", "missing": " **!**"}[c.status]


def _n(v: float | None) -> str:
    if v is None:
        return "-"
    return str(int(v)) if float(v).is_integer() else f"{v:.2f}"


def grid(cells: list[Cell]) -> str:
    """The full grid as Markdown: one row per chamber, then the figure cells, then every gap that
    has no reason."""
    by_chamber: dict[tuple[str, str], dict[str, Cell]] = defaultdict(dict)
    days_action: dict[str, Cell] = {}
    figures: dict[str, list[Cell]] = defaultdict(list)
    for c in cells:
        if c.measure in DATA:
            by_chamber[(abbr_of(c.jurisdiction_id), c.chamber_id)][c.measure] = c
        elif c.measure == "days_since_action":
            days_action[abbr_of(c.jurisdiction_id)] = c
        else:
            figures[abbr_of(c.jurisdiction_id)].append(c)
    out = [
        "Cells: `g` = short with a reason (accepted gap), `**!**` = short with no reason.",
        "",
        "| jur | chamber | days act | " + " | ".join(SHORT[m] for m in DATA) + " |",
        "|---|---|---|" + "---|" * len(DATA),
    ]
    for (abbr, chamber), row in sorted(by_chamber.items()):
        da = days_action.get(abbr)
        out.append(
            f"| {abbr} | {chamber} | {_fmt(da) if da else '-'} | "
            + " | ".join(_fmt(row[m]) if m in row else "" for m in DATA)
            + " |"
        )
    out += [
        "",
        "| jur | panels ok | map modes ok | scores ok | figures short, no reason |",
        "|---|---|---|---|---|",
    ]
    for abbr in sorted(figures):
        fs = figures[abbr]
        counts = []
        for kind in ("panel", "map_mode", "score"):
            k = [c for c in fs if c.measure == kind]
            counts.append(f"{sum(c.status == 'ok' for c in k)}/{len(k)}")
        bad = ", ".join(
            f"{c.chamber_id + ':' if c.chamber_id else ''}{c.item}"
            for c in fs
            if c.status == "missing"
        )
        out.append(f"| {abbr} | " + " | ".join(counts) + f" | {bad or '-'} |")
    missing = [c for c in cells if c.status == "missing"]
    out += ["", f"Gaps with no reason: {len(missing)}", ""]
    for c in missing:
        out.append(
            f"- {abbr_of(c.jurisdiction_id)} {c.chamber_id or '(all)'} {c.measure}"
            f"{' ' + c.item if c.item else ''}: value {_n(c.value)},"
            f" expected {_n(c.expected)} {json.dumps(c.detail, default=str)}"
        )
    gaps = [c for c in cells if c.status == "gap"]
    out += ["", f"Accepted gaps (with a reason): {len(gaps)}", ""]
    reasons: dict[str, list[str]] = defaultdict(list)
    for c in gaps:
        reasons[c.reason or ""].append(
            f"{abbr_of(c.jurisdiction_id)}{':' + c.chamber_id if c.chamber_id else ''}"
            f" {c.measure}{' ' + c.item if c.item else ''}"
        )
    for reason, where in sorted(reasons.items(), key=lambda x: -len(x[1])):
        out.append(
            f"- {reason} ({len(where)}): {', '.join(where[:12])}"
            + (" ..." if len(where) > 12 else "")
        )
    return "\n".join(out)


FIELDS = (
    "jurisdiction_id",
    "chamber_id",
    "measure",
    "item",
    "value",
    "expected",
    "detail",
    "session_id",
)


def cells_from_rows(rows: list[dict[str, object]] | list[list[object]]) -> list[Cell]:
    """Rows from the audit SQL, as objects or as arrays in FIELDS order (json_build_array)."""
    out = []
    for raw in rows:
        r = raw if isinstance(raw, dict) else dict(zip(FIELDS, raw, strict=True))
        detail = r.get("detail") or {}
        out.append(
            Cell(
                str(r["jurisdiction_id"]),
                str(r["chamber_id"]),
                str(r["measure"]),
                str(r["item"]),
                None if r.get("value") is None else float(r["value"]),  # type: ignore[arg-type]
                None if r.get("expected") is None else float(r["expected"]),  # type: ignore[arg-type]
                detail if isinstance(detail, dict) else json.loads(str(detail)),
                None if r.get("session_id") is None else str(r["session_id"]),
            )
        )
    evaluate(out)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kestrel_ingest.coverage")
    ap.add_argument("--today", type=date.fromisoformat, default=None)
    ap.add_argument("--audit", action="store_true", help="read-only; print the grid")
    ap.add_argument("--audit-sql", metavar="DAY", type=date.fromisoformat)
    ap.add_argument("--vote-audit-sql", action="store_true", help="print the vote audit SQL")
    ap.add_argument("--from-json", metavar="FILE")
    args = ap.parse_args(argv)
    if args.vote_audit_sql:
        print(AUDIT)
        return 0
    if args.audit_sql:
        print(query(f"'{args.audit_sql.isoformat()}'"))
        return 0
    if args.from_json:
        with open(args.from_json) as f:
            print(grid(cells_from_rows(json.load(f))))
        return 0
    from kestrel_ingest.db import connect

    now = datetime.now(UTC)
    today = args.today or now.date()
    conn = connect(_url())
    try:
        if args.audit:
            conn.cursor().execute("start transaction read only")
            print(grid(measure(conn, today)))
            cur = conn.cursor()
            cur.execute(AUDIT)
            print(
                "\n| Jurisdiction | Writer | Committee on floor | Floor in committee | Unresolved |"
                "\n|---|---|---:|---:|---:|"
            )
            for jurisdiction, writer, count, linked, unresolved in cur.fetchall():
                print(f"| {abbr_of(jurisdiction)} | {writer} | {count} | {linked} | {unresolved} |")
            conn.rollback()
            return 0
        channels = channels_from_env()
        if not channels:
            print("coverage: no alert channel is set; incidents are recorded only", file=sys.stderr)
        counts = run(conn, channels, now, today, page_url())
    finally:
        conn.close()
    print(f"coverage: {counts}")
    return 1 if counts.get("send_failed") else 0


if __name__ == "__main__":
    sys.exit(main())
