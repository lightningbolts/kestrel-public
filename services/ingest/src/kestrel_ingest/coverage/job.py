"""The nightly coverage job (K-175, decision 0265).

1. Runs the measures query (coverage/measures.py) for the day.
2. Gives each cell a status: 'ok' when it reaches its expected value; otherwise 'gap' when there is
   a reason, and 'missing' when there is none. Reasons, in order:
   * the capability behind the cell is an accepted gap (coverage/capabilities.py);
   * the jurisdiction has no session loaded, or (for the days measures) no session in progress;
   * the dashboard job stated one (ml.dashboard_panels facts 'reasons', K-173);
   * a figure cell's data is short upstream (the unity panel with no roll calls), so the alert
     is raised once, on the upstream cell.
3. Writes ingest.coverage, keeping the value before as previous_value.
4. Opens an incident for each 'missing' cell, and for each cell that fell since the last run
   (a share by more than 5 points, a count by more than 10%, a figure that disappeared); closes
   a 'missing' incident when the cell is no longer missing, and a 'drop' when the value is back.
5. Sends one digest per channel through the health alert channels (kestrel_ingest.health.notify;
   test mode outside production), listing the incidents that channel has not been told about.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, cast

from kestrel_ingest.coverage.capabilities import jurisdiction_capabilities
from kestrel_ingest.coverage.measures import (
    DROP_COUNT,
    DROP_SHARE,
    MAP_MODES,
    MEASURES,
    SCORES,
    SEATS_SITTING_FLOOR,
    query,
)
from kestrel_ingest.health.notify import Channel, Notice

# The grid counts every session on a dashboard in one statement, which outgrew the database's
# 2 minute limit (K-1172, decision 0958). It runs once a night, so it gets a limit of its own.
MEASURE_TIMEOUT = "10min"
DIGEST_LIMIT = 60  # incidents listed in one notice; the rest are counted

# The measure each figure cell depends on. When that measure is short in every chamber (or the
# score's own chamber), the figure is short for the same reason.
PANEL_NEEDS = {
    "makeup": "seats_sitting",
    "pace": "bills",
    "topics": "bills",
    "bottlenecks": "bills",
    "passage_time": "bills",
    "sponsors": "sponsors_linked",
    "sponsor_success": "sponsors_linked",
    "bipartisan": "sponsors_linked",
    "committees": "committees",
    "unity": "roll_calls",
    "summary": "bills",
}
MODE_NEEDS = {
    "bills": "bills",
    "recent": "bills",
    "pace": "bills",
    "enacted": "bills",
    "velocity": "bills",
    "bipartisan": "sponsors_linked",
    "topics": "bills",
    "legislators": "seats_sitting",
    "senate": "seats_sitting",
    "representation": "district_seats",
}
# The district map's reason codes for a blank score (kestrel_ml.dashboards.maps.REASONS, decision
# 0266). A code about the legislature itself is an accepted gap, in these words. A code about
# missing data follows that data's cell: short there, the score carries its reason; ok there, the
# two disagree and the score alerts.
SCORE_ACCEPTED = {
    "nonpartisan": "The chamber is nonpartisan, so the party scores do not apply.",
    "no_major_parties": "No member is a Democrat or a Republican, so party scores do not apply.",
    "no_party_majority": "No floor roll call had a party majority to vote with.",
    "no_cosponsored_bills": "No current member is the prime sponsor of a bill with a cosponsor.",
    "prime_only": "The source lists only each bill's prime sponsor, so no bill has two sponsors.",
    "no_passed_bills": "No bill sponsored by a current member has passed its first chamber.",
    "no_sponsored_bills": "No current member is the prime sponsor of a bill this session.",
    "committee_sponsors": (
        "Most bills this session are sponsored by committees, leaving too few"
        " legislator-sponsored bills to score."
    ),
}
SCORE_DATA = {
    "no_bills": "bills",
    "no_roll_calls": "roll_calls",
    "no_casts": "casts_linked",
    "casts_unlinked": "casts_linked",
    "casts_not_current": "casts_linked",
    "sponsors_unlinked": "sponsors_linked",
    "no_sponsors": "sponsors_linked",
}
# A chamber measure that has nothing to count when another is short: no roll calls means no casts
# to link and no last vote. The alert is raised on the measure it follows.
DATA_NEEDS = {
    "versions_text": "bills",
    "actions": "bills",
    "sponsors_linked": "bills",
    "casts_linked": "roll_calls",
    "days_since_vote": "roll_calls",
    "committees_with_members": "committees",
}
SCORE_NEEDS = {
    "unity": "casts_linked",
    "missed_rate": "casts_linked",
    "cosponsor_bipartisan": "sponsors_linked",
}

assert set(MODE_NEEDS) == set(MAP_MODES) and set(SCORE_NEEDS) == set(SCORES)


@dataclass
class Cell:
    jurisdiction_id: str
    chamber_id: str
    measure: str
    item: str
    value: float | None
    expected: float | None
    detail: dict[str, Any]
    session_id: str | None
    status: str = "ok"
    reason: str | None = None
    previous_value: float | None = None
    dropped: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.jurisdiction_id, self.chamber_id, self.measure, self.item)

    @property
    def abbr(self) -> str:
        return abbr_of(self.jurisdiction_id)


def abbr_of(jurisdiction_id: str) -> str:
    if jurisdiction_id.endswith("country:us/government"):
        return "us"
    return jurisdiction_id.split("/")[-2].split(":")[-1]


def read_cells(conn: Any, today: date) -> list[Cell]:
    cur = conn.cursor()
    cur.execute("select current_setting('statement_timeout')")
    before = cur.fetchone()[0]
    cur.execute("select set_config('statement_timeout', %s, true)", (MEASURE_TIMEOUT,))
    cur.execute(query(), (today,))
    rows = cur.fetchall()
    cur.execute("select set_config('statement_timeout', %s, true)", (before,))
    out = []
    for jid, chamber, measure, item, value, expected, detail, session_id in rows:
        detail = detail if isinstance(detail, dict) else json.loads(detail)
        out.append(
            Cell(
                jid,
                chamber,
                measure,
                item,
                None if value is None else float(value),
                None if expected is None else float(expected),
                detail,
                session_id,
            )
        )
    return out


def short(cell: Cell) -> bool:
    """True when the cell does not reach its expected value."""
    m = MEASURES[cell.measure]
    v = cell.value
    if cell.measure == "seats_sitting":
        if cell.expected is None:
            return True  # no seat count to measure against
        return v is None or v > cell.expected or v < SEATS_SITTING_FLOOR * cell.expected
    if cell.measure == "district_seats":
        return cell.expected is None or v != cell.expected
    if v is None:
        return True
    target = m.expected if m.expected is not None else cell.expected
    if target is None:
        return False
    return v > target if m.at_most else v < target


def evaluate(cells: list[Cell]) -> None:
    """Fill in each cell's expected value, status, and reason."""
    caps = {}
    by_key = {c.key: c for c in cells}
    # Data cells first, so figure cells can read their upstream status.
    data = [c for c in cells if MEASURES[c.measure].capability is not None]
    data.sort(key=lambda c: c.measure in DATA_NEEDS)  # the measures others follow go first
    figures = [c for c in cells if MEASURES[c.measure].capability is None]
    for c in data + figures:
        m = MEASURES[c.measure]
        if m.expected is not None:
            c.expected = m.expected
        if not short(c):
            c.status, c.reason = "ok", None
            continue
        if c.abbr not in caps:
            caps[c.abbr] = jurisdiction_capabilities(c.abbr)
        c.reason = _reason(c, caps[c.abbr], cells, by_key)
        c.status = "gap" if c.reason else "missing"


def _reason(
    c: Cell, caps: dict[str, Any], cells: list[Cell], by_key: dict[Any, Cell]
) -> str | None:
    m = MEASURES[c.measure]
    if c.measure in ("seats_sitting", "district_seats") and c.expected is None:
        # No seat count to measure against: the seat_totals capability says why, or nothing does.
        return cast("str | None", caps["seat_totals"].reason)
    if m.capability is not None:
        cap = caps[m.capability]
        if cap.reason:
            return cast(str, cap.reason)
        up = by_key.get((c.jurisdiction_id, c.chamber_id, DATA_NEEDS.get(c.measure, ""), ""))
        if up is not None and up.status != "ok":
            return _follows(up)
        if c.session_id is None and c.measure not in (
            "seats_sitting",
            "district_seats",
            "committees",
        ):
            return "The dashboard has no session in effect."
        if m.at_most and not c.detail.get("in_session"):
            return "No session is in progress."
        return None
    stated = c.detail.get("stated")
    if c.measure == "score" and stated:
        code = str(stated)
        if code in SCORE_ACCEPTED:
            return SCORE_ACCEPTED[code]
        if code in SCORE_DATA:
            up = by_key.get((c.jurisdiction_id, c.chamber_id, SCORE_DATA[code], ""))
            return _follows(up) if up is not None and up.status != "ok" else None
        return f"The district map says: {code}."
    if stated:
        return str(stated)
    if c.session_id is None:
        return "The dashboard has no session in effect."
    needs = {"panel": PANEL_NEEDS, "map_mode": MODE_NEEDS, "score": SCORE_NEEDS}[c.measure][c.item]
    upstream: list[Cell]
    if c.measure == "score":
        one = by_key.get((c.jurisdiction_id, c.chamber_id, needs, ""))
        upstream = [one] if one is not None else []
    else:
        upstream = [
            x
            for x in cells
            if x.jurisdiction_id == c.jurisdiction_id and x.measure == needs and x.item == ""
        ]
    if upstream and all(u.status != "ok" for u in upstream):
        return _follows(upstream[0])
    return None


def _follows(up: Cell) -> str:
    """The reason a cell inherits from the cell it follows, naming the first cell in the chain."""
    if up.reason and up.reason.startswith("Follows "):
        return up.reason
    return f"Follows {up.measure}: " + (up.reason or "short, alerted there")


def mark_drops(cells: list[Cell], previous: dict[tuple[str, str, str, str], float | None]) -> None:
    for c in cells:
        before = previous.get(c.key)
        c.previous_value = before
        if before is None or c.value is None and before is None:
            continue
        m = MEASURES[c.measure]
        if m.at_most or c.measure in ("seats_sitting", "district_seats"):
            continue  # days grow on their own; seats are checked against the count each night
        now = c.value or 0.0
        if m.share:
            c.dropped = before - now > DROP_SHARE
        elif m.capability is None:
            c.dropped = before >= 1 and now < 1
        else:
            c.dropped = before > 0 and (before - now) / before > DROP_COUNT


UPSERT = """
insert into ingest.coverage (jurisdiction_id, chamber_id, measure, item, session_id, value,
  expected, status, reason, detail, previous_value, measured_at)
values (%s, %s, %s, %s, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s, %s)
on conflict (jurisdiction_id, chamber_id, measure, item) do update set
  session_id = excluded.session_id, value = excluded.value, expected = excluded.expected,
  status = excluded.status, reason = excluded.reason, detail = excluded.detail,
  previous_value = excluded.previous_value, measured_at = excluded.measured_at
"""


def write_cells(conn: Any, cells: list[Cell], now: datetime) -> None:
    cur = conn.cursor()
    if cells:
        cur.execute(
            "insert into ingest.coverage (jurisdiction_id, chamber_id, measure, item, session_id,"
            " value, expected, status, reason, detail, previous_value, measured_at)"
            " select j, c, m, i, s, v, e, st, r, d, pv, %s"
            " from unnest(%s::text[], %s::text[], %s::text[], %s::text[], %s::uuid[],"
            " %s::double precision[], %s::double precision[], %s::text[], %s::text[],"
            " %s::jsonb[], %s::double precision[])"
            " as x(j, c, m, i, s, v, e, st, r, d, pv)"
            " on conflict (jurisdiction_id, chamber_id, measure, item) do update set"
            " session_id = excluded.session_id, value = excluded.value,"
            " expected = excluded.expected, status = excluded.status, reason = excluded.reason,"
            " detail = excluded.detail, previous_value = excluded.previous_value,"
            " measured_at = excluded.measured_at",
            (
                now,
                [c.key[0] for c in cells],
                [c.key[1] for c in cells],
                [c.key[2] for c in cells],
                [c.key[3] for c in cells],
                [c.session_id for c in cells],
                [c.value for c in cells],
                [c.expected for c in cells],
                [c.status for c in cells],
                [c.reason for c in cells],
                [json.dumps(c.detail, default=str) for c in cells],
                [c.previous_value for c in cells],
            ),
        )
    # A cell the query no longer returns (a chamber or panel gone) is removed.
    cur.execute("delete from ingest.coverage where measured_at < %s", (now,))


def read_previous(conn: Any) -> dict[tuple[str, str, str, str], float | None]:
    cur = conn.cursor()
    cur.execute("select jurisdiction_id, chamber_id, measure, item, value from ingest.coverage")
    return {(a, b, c, d): v for a, b, c, d, v in cur.fetchall()}


def _detail(c: Cell) -> dict[str, Any]:
    return {
        "label": label(c),
        "value": c.value,
        "expected": c.expected,
        "before": c.previous_value,
        "share": MEASURES[c.measure].share,
        "counts": c.detail,
    }


def label(c: Cell) -> str:
    where = c.chamber_id or c.abbr.upper()
    what = MEASURES[c.measure].words
    return f"{where}: {what}" + (f" ({c.item})" if c.item else "")


def update_incidents(conn: Any, cells: list[Cell], now: datetime) -> dict[str, int]:
    cur = conn.cursor()
    cur.execute(
        "select jurisdiction_id, chamber_id, measure, item, reason, detail"
        " from ingest.coverage_incidents where closed_at is null"
    )
    open_ = {}
    for jid, chamber, measure, item, reason, detail in cur.fetchall():
        open_[(jid, chamber, measure, item, reason)] = (
            detail if isinstance(detail, dict) else json.loads(detail)
        )
    opened = closed = 0
    seen = set()
    for c in cells:
        for reason, now_bad in (("missing", c.status == "missing"), ("drop", c.dropped)):
            k = (*c.key, reason)
            seen.add(k)
            if now_bad and k not in open_:
                cur.execute(
                    "insert into ingest.coverage_incidents (jurisdiction_id, chamber_id, measure,"
                    " item, opened_at, reason, detail) values (%s, %s, %s, %s, %s, %s, %s::jsonb)",
                    (*c.key, now, reason, json.dumps(_detail(c), default=str)),
                )
                opened += 1
                continue
            if k not in open_ or now_bad:
                continue
            recovered = c.status != "missing"
            if reason == "drop":
                before = open_[k].get("before")
                recovered = c.value is not None and before is not None and c.value >= before
            if recovered:
                _close(cur, k, now)
                closed += 1
    for k in open_:
        if k not in seen:  # the cell is gone
            _close(cur, k, now)
            closed += 1
    return {"opened": opened, "closed": closed}


def _close(cur: Any, k: tuple[str, ...], now: datetime) -> None:
    cur.execute(
        "update ingest.coverage_incidents set closed_at = %s where jurisdiction_id = %s"
        " and chamber_id = %s and measure = %s and item = %s and reason = %s and closed_at is null",
        (now, *k),
    )


def _line(reason: str, detail: dict[str, Any]) -> str:
    share = bool(detail.get("share"))
    value, expected = detail.get("value"), detail.get("expected")
    if reason == "drop":
        before = _num(detail.get("before"), share)
        return f"{detail.get('label')}: fell from {before} to {_num(value, share)}"
    return (
        f"{detail.get('label')}: {_num(value, share)} (needs {_num(expected, share)}),"
        " no reason recorded"
    )


def _num(v: Any, share: bool = False) -> str:
    if v is None:
        return "none"
    f = float(v) * (100 if share else 1)
    text = str(int(f)) if f.is_integer() else f"{f:.1f}"
    return text + ("%" if share else "")


def send_digests(
    conn: Any, channels: list[Channel], now: datetime, url: str = ""
) -> dict[str, int]:
    """One notice per channel: incidents it has not announced (opened) or closed since."""
    sent = failed = 0
    cur = conn.cursor()
    for ch in channels:
        cur.execute(
            "select jurisdiction_id, chamber_id, measure, item, reason, opened_at, closed_at,"
            " detail, notices from ingest.coverage_incidents"
            " where (closed_at is null and not notices ? %s)"
            "    or (closed_at is not null and notices ? %s and not notices ? %s)"
            " order by opened_at, jurisdiction_id, chamber_id, measure, item",
            (f"alert:{ch.name}", f"alert:{ch.name}", f"recovery:{ch.name}"),
        )
        rows = cur.fetchall()
        if not rows:
            continue
        alerts = [r for r in rows if r[6] is None]
        recoveries = [r for r in rows if r[6] is not None]
        lines = []
        for r in alerts[:DIGEST_LIMIT]:
            d = r[7] if isinstance(r[7], dict) else json.loads(r[7])
            lines.append("- " + _line(r[4], d))
        if len(alerts) > DIGEST_LIMIT:
            lines.append(f"- and {len(alerts) - DIGEST_LIMIT} more")
        if recoveries:
            lines.append(f"Recovered: {len(recoveries)} cell(s) are back.")
        if url:
            lines.append(f"Coverage: {url}")
        subject = (
            f"Kestrel coverage: {len(alerts)} alert(s)"
            if alerts
            else (f"Kestrel coverage: {len(recoveries)} cell(s) recovered")
        )
        notice = Notice(
            "alert" if alerts else "recovery",
            subject,
            "\n".join(lines),
            f"coverage|{now.isoformat()}|{ch.name}",
        )
        try:
            ch.send(notice)
        except Exception as e:  # one channel's failure never blocks the others
            print(f"coverage: notice to {ch.name} failed: {e}", file=sys.stderr)
            failed += 1
            continue
        for r in rows:
            key = f"{'alert' if r[6] is None else 'recovery'}:{ch.name}"
            cur.execute(
                "update ingest.coverage_incidents set notices = notices"
                " || jsonb_build_object(%s::text, %s::text) where jurisdiction_id = %s"
                " and chamber_id = %s and measure = %s and item = %s and reason = %s"
                " and opened_at = %s",
                (key, now.isoformat(), r[0], r[1], r[2], r[3], r[4], r[5]),
            )
        conn.commit()
        sent += 1
    return {"sent": sent, "send_failed": failed}


def measure(conn: Any, today: date) -> list[Cell]:
    """The grid for a day, with statuses and reasons, written nowhere."""
    cells = read_cells(conn, today)
    evaluate(cells)
    return cells


def run(
    conn: Any, channels: list[Channel], now: datetime, today: date, url: str = ""
) -> dict[str, int]:
    """One coverage run. Commits the grid and the incidents before any notice is sent."""
    cells = measure(conn, today)
    mark_drops(cells, read_previous(conn))
    write_cells(conn, cells, now)
    counts = update_incidents(conn, cells, now)
    conn.commit()
    counts.update(send_digests(conn, channels, now, url))
    counts["cells"] = len(cells)
    counts["missing"] = sum(1 for c in cells if c.status == "missing")
    counts["gaps"] = sum(1 for c in cells if c.status == "gap")
    counts["drops"] = sum(1 for c in cells if c.dropped)
    return counts
