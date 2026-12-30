"""The Pennsylvania roll call and floor result runner (K-108, decision 0225).

    python -m kestrel_ingest.adapters.pa_palegis.votes

Cron starts it every 5 minutes under `flock -n`. Each start reads three RSS feeds on palegis.us:

* **The House and Senate votes feeds.** Each new roll call on a measure is fetched once (its
  summary page, with every member's vote), stored raw, and written with `commit_bill_votes`, the
  path a state's own roll call feed takes (decision 0095): it takes over another source's copy
  of the same roll call without announcing it again, and a new roll call records
  `vote.recorded`. A roll call on no measure (the master roll call, a journal, a recess) is
  noted and not fetched. A roll call on a bill Kestrel does not hold yet (a resolution offered
  and adopted the same day) waits, without a request, until the bill runner brings the bill or
  `PENDING_DAYS` pass.
* **The House Daily Session Update feed.** Each new report (posted at adjournment) is fetched,
  stored raw, and its floor results (final passage, concurrence, resolutions adopted) become
  hints in `core.early_actions` (`pipeline.early`): the first time, one `action.added` event
  that names the report and says it is not yet the official record. When the Bill History XML
  brings the action, `settle` confirms it with no second alert, or corrects it with one.

A feed whose bytes have not changed since the last run is not stored again (rule 4). The first
run (no cursor) is a backfill: the roll calls in the feeds are written with no events, and the
reports already posted are noted without being read (the Bill History XML holds their actions).
"""

from __future__ import annotations

import hashlib
import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.pa_palegis.parse import (
    HINT_SOURCE,
    LOWER,
    PA,
    REPORTS_RSS,
    TZ,
    VOTES_RSS,
    VOTES_SOURCE,
    VoteItem,
    parse_roll_call,
    parse_session_report,
    report_day,
    rss_items,
    session_code,
    session_identifier,
    vote_items,
    vote_snap,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline import early
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import Event, commit_bill_votes, counts_match, record_events
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

PENDING_DAYS = 3  # how long a roll call waits for its bill
MAX_ATTEMPTS = 5  # failed fetches of one roll call or report before it is dropped


def _bill(conn: Any, code: str, bill_type: str, number: int) -> tuple[Any, str] | None:
    cur = conn.cursor()
    cur.execute(
        "select b.id, b.identifier from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s",
        (PA, session_identifier(code), bill_type, number),
    )
    row = cur.fetchone()
    conn.commit()
    return None if row is None else (row[0], str(row[1]))


def _people(conn: Any, chamber_id: str, on: date) -> dict[str, str]:
    """District code -> the one member who held that seat in the chamber on the day."""
    cur = conn.cursor()
    cur.execute(
        "select d.code, r.person_id::text from core.person_roles r"
        " join core.districts d on d.id = r.district_id"
        " where r.chamber_id = %s and r.start_date <= %s"
        " and (r.end_date is null or r.end_date > %s)",
        (chamber_id, on, on),
    )
    found: dict[str, set[str]] = {}
    for code, person in cur.fetchall():
        found.setdefault(str(code).lstrip("0"), set()).add(person)
    conn.commit()
    return {code: next(iter(p)) for code, p in found.items() if len(p) == 1}


def _store(ctx: RunContext, name: str, key: str, part: RawPart) -> int:
    return ctx.sink(RawObject(RawRef(VOTES_SOURCE, key), (part,)))[name]


def _feed(ctx: RunContext, name: str, url: str, shas: dict[str, str]) -> bytes | None:
    """A feed's body when it changed since the last run (stored raw first), else None."""
    part = fast.get_part(ctx.client, name, url)
    sha = hashlib.sha256(part.body).hexdigest()
    if shas.get(url) == sha:
        ctx.counts["feeds_unchanged"] += 1
        return None
    _store(ctx, name, f"{name}/{ctx.now:%Y%m%dT%H%M%S}", part)
    shas[url] = sha
    return part.body


def _item(entry: dict[str, Any]) -> VoteItem:
    return VoteItem(
        chamber=entry["chamber"],
        code=entry["code"],
        number=int(entry["number"]),
        url=entry["url"],
        bill_type=entry["bill_type"],
        base_number=int(entry["base_number"]),
        motion=entry.get("motion", ""),
        published=None,
    )


def _roll_call(ctx: RunContext, item: VoteItem, kind: RunKind) -> bool | None:
    """Fetch, store, and write one roll call. True when written, None when its bill is not in
    core yet (nothing fetched)."""
    assert item.bill_type is not None and item.base_number is not None
    if _bill(ctx.conn, item.code, item.bill_type, item.base_number) is None:
        return None
    part = fast.get_part(ctx.client, "roll_call", item.url)
    raw_id = _store(ctx, "roll_call", f"roll-call/{item.key}", part)
    roll = parse_roll_call(part.body)
    chamber_id = "pa-lower" if item.chamber == "H" else "pa-upper"
    seats = _people(ctx.conn, chamber_id, roll.voted_at.date())
    people = {key: seats.get(district or "") for _, key, _, district in roll.casts}
    snap = vote_snap(item, roll, people)
    if counts_match(snap) is False:
        ctx.counts["counts_mismatch"] += 1
    ctx.counts["casts_unlinked"] += sum(1 for c in snap.casts if c.person_id is None)
    done = commit_bill_votes(
        ctx.conn,
        [snap],
        source=VOTES_SOURCE,
        jurisdiction_id=PA,
        session_identifier=session_identifier(item.code),
        bill_type=item.bill_type,
        base_number=item.base_number,
        run_id=ctx.run_id,
        run_kind=kind,
        raw_object_id=raw_id,
    )
    if done is None:
        return None
    ctx.counts["votes_written"] += done.written
    ctx.counts["events"] += done.recorded
    ctx.counts["changed"] += done.written
    return True


def _report(ctx: RunContext, url: str, guid: str, kind: RunKind) -> None:
    part = fast.get_part(ctx.client, "session_report", url)
    raw_id = _store(ctx, "session_report", f"session-report/{guid}", part)
    report = parse_session_report(part.body)
    code = session_code(report.day)
    cur = ctx.conn.cursor()
    for result in report.results:
        bill = _bill(ctx.conn, code, result.bill_type, result.base_number)
        if bill is None:
            ctx.counts["unknown_bill"] += 1
            continue
        bill_id, identifier = bill
        # Lock the bill as the committer does, so a Bill History commit and this hint never
        # miss each other's rows (the K-151 rule).
        cur.execute("select 1 from core.bills where id = %s for update", (bill_id,))
        row = early.HintRow(
            bill_id=bill_id,
            identifier=identifier,
            source=HINT_SOURCE,
            chamber_id=LOWER,
            acted_on=report.day,
            family=result.family,
            prevailed=result.prevailed,
            yeas=result.yeas,
            nays=result.nays,
            description=result.line[:1000],
            source_ref=guid,
        )
        news = early.record_hint(cur, row, raw_id, ctx.run_id, live=kind == "live")
        ctx.counts["hints"] += 1
        ctx.counts["changed"] += 1
        if news is not None:
            key, payload = news
            event = Event("action.added", key, report.day, payload)
            ctx.counts["events"] += record_events(cur, bill_id, [event], ctx.run_id)
        ctx.conn.commit()


def run_votes(
    conn: Any, client: Any, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    value = load_cursor(conn, VOTES_SOURCE, PA).value
    session = fast.in_session(conn, PA, today)
    if not fast.is_due(
        has_cursor=bool(value),
        backfill_open=bool(value.get("backfill")),
        checked_at=value.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("pa-palegis-votes"),
    ):
        return None
    kind: RunKind = "live" if value and not value.get("backfill") else "backfill"
    shas: dict[str, str] = dict(value.get("feeds") or {})
    done: dict[str, list[int]] = {k: list(v) for k, v in (value.get("done") or {}).items()}
    pending: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in (value.get("pending") or {}).items()
    }
    reports: dict[str, Any] = dict(value.get("reports") or {})

    def save(ctx: RunContext, *, finished: bool) -> None:
        state: dict[str, Any] = {
            "feeds": shas,
            "done": done,
            "pending": pending,
            "reports": reports,
            "checked_at": now.isoformat(),
        }
        if kind == "backfill" and not finished:
            state["backfill"] = True
        save_cursor(ctx.conn, VOTES_SOURCE, PA, Cursor(state))

    def work(ctx: RunContext) -> None:
        save(ctx, finished=False)  # a stopped first run resumes as a backfill
        for chamber, url in sorted(VOTES_RSS.items()):
            body = _feed(ctx, f"votes_{chamber.lower()}", url, shas)
            if body is None:
                continue
            for item in vote_items(body, chamber):
                held = done.setdefault(f"{item.code}/{item.chamber}", [])
                if item.number in held or item.key in pending:
                    continue
                if item.bill_type is None:
                    ctx.counts["no_measure"] += 1
                    held.append(item.number)
                    continue
                pending[item.key] = {
                    "chamber": item.chamber,
                    "code": item.code,
                    "number": item.number,
                    "url": item.url,
                    "bill_type": item.bill_type,
                    "base_number": item.base_number,
                    "motion": item.motion,
                    "since": now.isoformat(),
                    "attempts": 0,
                    # A roll call first seen by the backfill is history wherever it is written.
                    "backfill": kind == "backfill",
                }
        for key in sorted(pending, key=lambda k: (k.rsplit("/", 1)[0], int(k.rsplit("/", 1)[1]))):
            entry = pending[key]
            item = _item(entry)
            try:
                wrote = _roll_call(ctx, item, "backfill" if entry.get("backfill") else kind)
            except Exception as e:  # one bad roll call must not stop the run
                ctx.conn.rollback()
                entry["attempts"] = int(entry.get("attempts", 0)) + 1
                ctx.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
                if entry["attempts"] >= MAX_ATTEMPTS:
                    ctx.errors.append({"ref": key, "error": "gave up"})
                    pending.pop(key)
                    done.setdefault(f"{item.code}/{item.chamber}", []).append(item.number)
                continue
            if wrote is None:
                ctx.counts["waiting_for_bill"] += 1
                if now - datetime.fromisoformat(entry["since"]) > timedelta(days=PENDING_DAYS):
                    ctx.errors.append({"ref": key, "error": "its bill never arrived"})
                    pending.pop(key)
                    done.setdefault(f"{item.code}/{item.chamber}", []).append(item.number)
                continue
            pending.pop(key)
            done.setdefault(f"{item.code}/{item.chamber}", []).append(item.number)
            ctx.counts["roll_calls"] += 1
            save(ctx, finished=False)

        body = _feed(ctx, "session_reports", REPORTS_RSS, shas)
        for post in rss_items(body) if body is not None else []:
            if not post.guid or post.guid in reports or report_day(post) is None:
                continue
            if kind == "backfill":
                reports[post.guid] = 0  # history: the Bill History XML has these actions
                ctx.counts["reports_noted"] += 1
                continue
            reports[post.guid] = {"url": post.link, "attempts": 0}
        # Each report is 0 once read, or its link and failed attempts while it waits.
        for guid, state in sorted(reports.items()):
            if not isinstance(state, dict):
                continue
            try:
                _report(ctx, str(state["url"]), guid, kind)
            except Exception as e:
                ctx.conn.rollback()
                attempts = int(state.get("attempts", 0)) + 1
                ctx.errors.append({"ref": guid, "error": f"{type(e).__name__}: {e}"})
                reports[guid] = 0 if attempts >= MAX_ATTEMPTS else {**state, "attempts": attempts}
                continue
            reports[guid] = 0
            ctx.counts["reports_read"] += 1
        # Forget roll call numbers of sessions that ended; keep the current session's.
        current = session_code(today)
        for k in [k for k in done if not k.startswith(current)]:
            done.pop(k)
        save(ctx, finished=True)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=VOTES_SOURCE,
        jurisdiction_id=PA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


class FeedsProbe:
    """The cheap check of poll mode (K-762, decision 0726): conditional GETs of the two votes
    feeds and the House Daily Session Update feed — the three feeds the run reads first — with
    their validators and last SHA-256 kept in memory. A feed whose bytes have not moved opens no
    run; a new roll call or report does."""

    def __init__(self) -> None:
        self.state = fast.SourceProbe()

    def __call__(self, client: Any) -> bool:
        urls = [VOTES_RSS[chamber] for chamber in sorted(VOTES_RSS)]
        return self.state.changed(client, [*urls, REPORTS_RSS])


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=VOTES_SOURCE,
        module="kestrel_ingest.adapters.pa_palegis.votes",
        run=lambda conn, client, store: run_votes(conn, client, store),
        probe=FeedsProbe(),
        jurisdiction_id=PA,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
