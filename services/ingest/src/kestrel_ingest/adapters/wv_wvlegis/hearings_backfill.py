"""Read West Virginia's published hearing history back to January 2025 (K-516, decision 0566).

    python -m kestrel_ingest.adapters.wv_wvlegis.hearings_backfill

The interim schedule answers any seven-day window; the House and Senate committee pages keep a
"Previous Agendas" table for every meeting the Legislature still publishes. This runner walks
the interim schedule first, one week at a time, then each standing committee's table, one
committee at a time. Every meeting is written as a backfill run: no events, no deliveries (rule
5). Its cursor keeps the next week and the next committee, so a restart resumes where it
stopped; reading the same window twice writes nothing new (rule 4). Every payload is stored raw
before it is parsed (rule 3).
"""

from __future__ import annotations

import re
import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.wv_wvlegis import hearings as H
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SINCE = H.SINCE
KEY = f"{H.SOURCE}:hearings-backfill"
_CODE = re.compile(r"(?:House|Senate)Committee\.cfm\?Chart=([a-z0-9]+)", re.I)


class ShapeChanged(ValueError):
    pass


def _save(ctx: RunContext, value: dict[str, Any]) -> None:
    value["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, KEY, H.JURISDICTION, Cursor(value))
    ctx.conn.commit()


def _state(
    value: dict[str, Any],
    *,
    phase: str,
    codes: list[str],
    code: int,
    week: date,
    ceiling: date,
) -> None:
    value.update(
        phase=phase,
        codes=codes,
        code=code,
        next=week.isoformat(),
        end=ceiling.isoformat(),
    )


def _read(ctx: RunContext, url: str, ref: str) -> tuple[bytes | None, int | None]:
    try:
        part = fast.get_part(ctx.client, "page", url)
    except Exception as e:
        ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
        return None, None
    ids = ctx.sink(RawObject(RawRef(H.SOURCE, ref), (part,)))
    return part.body, ids["page"]


def _commit(ctx: RunContext, meeting: H.Meeting, raw_id: int | None) -> None:
    H._commit(ctx, meeting, raw_id, live=False)


def _week(ctx: RunContext, day: date) -> bool:
    url = H.interim_url(day)
    body, raw_id = _read(ctx, url, f"interim/{day.isoformat()}")
    if body is None:
        return False
    try:
        meetings = H.parse_interim(body)
    except H.ShapeChanged as e:
        ctx.errors.append({"ref": f"interim/{day.isoformat()}", "error": str(e)})
        return False
    for meeting in meetings:
        _commit(ctx, H._agenda(ctx, meeting), raw_id)
    ctx.counts["weeks"] += 1
    ctx.counts["meetings"] += len(meetings)
    return True


def _codes(ctx: RunContext, url: str, ref: str) -> list[str] | None:
    body, _ = _read(ctx, url, ref)
    if body is None:
        return None
    found = []
    for code in _CODE.findall(body.decode("utf-8", "replace")):
        if code.lower() not in found:
            found.append(code.lower())
    if not found:
        ctx.errors.append({"ref": ref, "error": "the committee list changed shape"})
        return None
    return found


def _archive(ctx: RunContext, chamber_id: str, code: str, ceiling: date) -> bool:
    url = H.archive_url(chamber_id, code)
    body, raw_id = _read(ctx, url, f"archive/{chamber_id}/{code}")
    if body is None:
        return False
    try:
        meetings = H.parse_archive(body, chamber_id, ctx.now)
    except H.ShapeChanged as e:
        ctx.errors.append({"ref": f"archive/{chamber_id}/{code}", "error": str(e)})
        return False
    for meeting in meetings:
        if not SINCE <= meeting.starts_at.date() <= ceiling:
            continue
        _commit(ctx, H._agenda(ctx, meeting), raw_id)
    ctx.counts["committees"] += 1
    ctx.counts["meetings"] += len(meetings)
    return True


def _work(
    ctx: RunContext,
    *,
    start: date | None,
    end: date | None,
    limit: int | None,
) -> None:
    value = dict(load_cursor(ctx.conn, KEY, H.JURISDICTION).value)
    phase = str(value.get("phase") or "interim")
    week = date.fromisoformat(str(value["next"])) if value.get("next") else (start or SINCE)
    ceiling = date.fromisoformat(str(value["end"])) if value.get("end") else (end or ctx.today)
    codes = [str(c) for c in (value.get("codes") or [])]
    code = int(value.get("code") or 0)
    done = 0
    while True:
        if limit is not None and done >= limit:
            break
        if phase == "interim":
            if week > ceiling:
                phase, codes, code = "house", [], 0
                _state(value, phase=phase, codes=codes, code=code, week=week, ceiling=ceiling)
                _save(ctx, value)
                continue
            if not _week(ctx, week):
                break
            week += timedelta(days=7)
            _state(value, phase=phase, codes=[], code=0, week=week, ceiling=ceiling)
            _save(ctx, value)
            done += 1
        elif phase in ("house", "senate"):
            if not codes:
                url = H.HOUSE_MAIN if phase == "house" else H.SENATE_MAIN
                found = _codes(ctx, url, f"main/{phase}")
                if found is None:
                    break
                codes, code = found, 0
                _state(value, phase=phase, codes=codes, code=code, week=week, ceiling=ceiling)
                _save(ctx, value)
                continue
            if code >= len(codes):
                phase = "senate" if phase == "house" else "done"
                codes, code = [], 0
                _state(value, phase=phase, codes=[], code=0, week=week, ceiling=ceiling)
                _save(ctx, value)
                continue
            chamber = "wv-lower" if phase == "house" else "wv-upper"
            if not _archive(ctx, chamber, codes[code], ceiling):
                break
            code += 1
            _state(value, phase=phase, codes=codes, code=code, week=week, ceiling=ceiling)
            _save(ctx, value)
            done += 1
        else:
            break
    _state(value, phase=phase, codes=codes, code=code, week=week, ceiling=ceiling)
    _save(ctx, value)


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: int | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, H.TZ)
    session = fast.in_session(conn, H.JURISDICTION, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=KEY,
        jurisdiction_id=H.JURISDICTION,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(ctx, start=start, end=end, limit=limit),
    )


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return fast.main(
        argv,
        source=KEY,
        module="kestrel_ingest.adapters.wv_wvlegis.hearings_backfill",
        run=lambda conn, client, store: run(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
