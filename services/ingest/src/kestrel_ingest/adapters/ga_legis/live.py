"""The Georgia fast adapter's live runner (K-115, decisions 0149, 0309 and 0349).

    python -m kestrel_ingest.adapters.ga_legis.live

Cron starts it every 2 minutes under `flock -n` (infra/cron/crontab). While a dated Georgia
session covers today it polls at every start; otherwise at its idle pace, every 5 minutes
(`fast.is_due`, decision 0461). The vote lists are read at every poll; in session the search
sweep runs every SWEEP_EVERY (every other start), so a status change lands within about 5
minutes (K-271, decision 0349).

**Between sessions** (K-419, decision 0477) the site has no change list, no conditional GET and
no hearing list the adapter reads, so the cheap check at every idle start is the token and the
two vote lists (3 requests; an unchanged list is not stored). The search sweep (about 22 pages,
each compared by its bytes, then only changed rows' bills) runs every SWEEP_IDLE, and the
rotation (ROTATE_OUT_OF_SESSION bills) only on the first sweep of an Eastern day (`rotated_on`),
so the idle starts stay under about 2,000 requests a day to the host.

**What it watches.** The site's current session, and any session whose core.sessions row covers
today (a special session), from the API's session list, read once a day.

**A live run** fetches only what changed:

* *Bills.* The search sweep (every SWEEP_EVERY) reads every page of each watched session (250
  measures a page, about 22 in 2025-2026). A page whose bytes match the last sweep's is not
  stored again or parsed (rule 4). Each row of a changed page gives a marker (`Row.marker`: a
  digest of its status, status date, caption, sponsors and committees); only a bill whose
  marker differs from the one the cursor keeps is queued, and a run fetches at most
  BILLS_PER_RUN of the queue (`Legislation/detail`), stores each raw, parses and commits it;
  the rest wait for the next run. Each sweep also reads again ROTATE_IN_SESSION bills in
  rotation (ROTATE_OUT_OF_SESSION once a day out of session, `rotated_on`), those whose status
  moved in the last RECHECK_DAYS days first, for a change the row does not show (a new version
  under the same status). A failed bill is retried, at most RETRY_PER_RUN a run.
* *Roll calls.* Each chamber's vote list is read; an unchanged list is not stored again. Only a
  roll call id the cursor has not done is fetched (`Vote/detail`) and written with
  `commit_bill_votes` under its own raw source, `ga-legis-votes`, Georgia's roll call source in
  `pipeline.precedence`: a bill snapshot (which carries no votes) never removes them, and the
  roll call takes over Open States' copy of it without a second vote.recorded (decision 0095).
  A local calendar is one roll call on several bills; it is written to each. A roll call
  retried (its bill not in core yet) is read back from the raw store, not fetched again: a
  posted roll call does not change.

**The first run** (no cursor) is a backfill: every bill and roll call of the watched sessions,
with no events and no deliveries (rule 5). It saves its cursor every BACKFILL_CHUNK bills or
roll calls, and stops after BACKFILL_BUDGET details, so no one run holds a database connection
for the two hours the whole backfill takes (K-232). The next start goes on with it, still as a
backfill. A session first seen after the first run is backfilled the same way.

**Failures.** A bill or roll call that fails is logged and retried by later runs, as a backfill
when it failed in one, up to MAX_ATTEMPTS runs. A roll call on a bill core does not hold yet is
retried up to MAX_NO_BILL runs. A search page or vote list of an unknown shape stops the run
(`ShapeChanged`).

**Raw first** (rule 3): every answer is stored before it is parsed. The bearer token is never
stored. Requests go through PoliteClient at 1 per second (rule 12) with the rule 13 User-Agent.
"""

from __future__ import annotations

import hashlib
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ga_legis import api, hearings
from kestrel_ingest.adapters.ga_legis import parse as p
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes, commit_snapshot, counts_match
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

SOURCE, GA, TZ = api.SOURCE, p.GA, api.TZ
MODULE = "kestrel_ingest.adapters.ga_legis.live"
BACKFILL_CHUNK = 25  # bills or roll calls between saved backfill progress
BACKFILL_BUDGET = 600  # details one backfill run fetches before it stops (about 10 minutes)
MAX_PAGES = 60  # a session has about 22 search pages; stop well past it if paging never ends
RECHECK_DAYS = 2  # the rotation reads first the bills whose status moved this recently
SESSIONS_EVERY = timedelta(hours=24)
SWEEP_EVERY = timedelta(minutes=4) - timedelta(seconds=30)  # every other start; cron jitter
# Between sessions (K-419, decision 0477): the vote lists at every idle start (every 5 minutes),
# the search sweep every SWEEP_IDLE, and the rotation once an Eastern day.
SWEEP_IDLE = timedelta(minutes=30)
BILLS_PER_RUN = 60  # changed bills a live run commits; the rest stay queued for the next run
RETRY_PER_RUN = 10  # failed bills a live run retries, fewest attempts first
ROTATE_IN_SESSION = 3  # bills each in-session sweep reads again, in rotation
ROTATE_OUT_OF_SESSION = 50  # the same for the first sweep of a day out of session
REUSE_DAYS = 30  # a roll call stored this recently is read back, not fetched again
MAX_ATTEMPTS = 12  # runs a failing bill or roll call is retried before it is dropped
MAX_NO_BILL = 84  # a week of in-session runs for a roll call whose bill core lacks
CHAMBERS = {"House": (api.HOUSE, p.LOWER), "Senate": (api.SENATE, p.UPPER)}


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def ensure_session(conn: Any, s: p.GaSession) -> None:
    """The core.sessions row the bills belong to. Open States normally made it first, with its
    dates; then it is left as it is."""
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, %s, true) on conflict (jurisdiction_id, identifier) do nothing",
        (GA, s.identifier, s.name, s.kind),
    )
    conn.commit()


@dataclass(frozen=True)
class Member:
    person_id: str
    chamber_id: str
    district: str | None
    family: str
    start: date | None
    end: date | None

    def serving(self, chamber_id: str, district: str, on: date) -> bool:
        return (
            self.chamber_id == chamber_id
            and self.district == district
            and (self.start is None or self.start <= on)
            and (self.end is None or on < self.end)
        )


def members(conn: Any) -> list[Member]:
    cur = conn.cursor()
    cur.execute(
        "select p.id::text, r.chamber_id, d.code, coalesce(p.family_name, ''),"
        " r.start_date, r.end_date from core.person_roles r"
        " join core.people p on p.id = r.person_id"
        " left join core.districts d on d.id = r.district_id"
        " where r.chamber_id in (%s, %s) and p.merged_into is null",
        (p.LOWER, p.UPPER),
    )
    out = [Member(str(a), str(b), c, str(f), s, e) for a, b, c, f, s, e in cur.fetchall()]
    conn.commit()
    return out


def match_cast(found: list[Member], printed: str, chamber_id: str, on: date) -> str | None:
    """A cast's person: the one member who held the printed district in the chamber that day,
    when the printed family name is theirs ('ADESANYA, 43RD')."""
    family, district = p.cast_name(printed)
    if district is None:
        return None
    hits = {
        m.person_id
        for m in found
        if m.serving(chamber_id, district, on) and m.family.upper() == family.upper()
    }
    return hits.pop() if len(hits) == 1 else None


class Runner:
    """One run's work over the cursor `value`, which it updates in place. The cursor:

    * `watch`: the sessions polled, by library ('20252026'): id, name, current; `sessions_on`.
    * `state`: per library, once its backfill is done: `markers` (legislation id -> marker),
      `pages` (page -> SHA-256 of its last stored body), `lists` (chamber -> the vote list's
      SHA-256), `done` (roll call ids written or skipped), `retry` and `vote_retry` (id ->
      attempts, whether it failed in a backfill), `queue` (bills whose row changed, not yet
      committed: id -> marker), `recent` (id -> status date, for bills whose status moved in
      the last RECHECK_DAYS days), `rotated` (the last bill the rotation read), `rotated_on` (the
      Eastern day of the last rotation out of session).
    * `backfill`: per library, until its backfill is done: the same, with `pending` (the bills
      left) and `votes_pending` (the roll calls left).
    * `first_run_on`, `checked_at`.
    """

    def __init__(
        self, ctx: RunContext, value: dict[str, Any], now: datetime, rotate: int | None = None
    ) -> None:
        self.ctx = ctx
        self.value = value
        self.now = now
        self.today = ctx.today
        self.budget = BACKFILL_BUDGET
        self.rotate = rotate
        self._members: list[Member] | None = None

    # -- requests ---------------------------------------------------------------------------

    def get(self, name: str, source: str, key: str, url: str) -> tuple[bytes, int]:
        part = fast.get_part(self.ctx.client, name, url)
        ids = self.ctx.sink(RawObject(RawRef(source, key), (part,)))
        return part.body, ids[name]

    def search_page(self, s: p.GaSession, page: int, held: str | None) -> bytes | None:
        """One search page, stored raw unless its bytes match `held`. b'' past the last page
        (the site answers 204); None when unchanged."""
        resp = self.ctx.client.post(api.search_url(page), api.search_body(s.id))
        if resp.status == 204:
            return b""
        if resp.status != 200:
            raise fast.FetchFailed(f"{resp.url}: HTTP {resp.status}")
        if held is not None and _sha(resp.body) == held:
            return None
        part = fast.part_of("search", resp)
        self.ctx.sink(RawObject(RawRef(SOURCE, f"{s.library}/search/{page}"), (part,)))
        return part.body

    # -- sessions ---------------------------------------------------------------------------

    def sessions(self) -> list[p.GaSession]:
        at = self.value.get("sessions_at")
        refreshed = not at or self.now - datetime.fromisoformat(at) >= SESSIONS_EVERY
        if refreshed:
            body, _ = self.get("sessions", SOURCE, f"sessions/{self.today}", api.sessions_url())
            found = p.parse_sessions(body)
            covering = self._covering()
            watch = [
                s
                for s in found
                if s.identifier is not None and (s.current or s.identifier in covering)
            ]
            self.value["watch"] = [
                {"id": s.id, "library": s.library, "name": s.name, "current": s.current}
                for s in watch
            ]
            self.value["sessions_at"] = self.now.isoformat()
        out = [
            p.GaSession(int(w["id"]), str(w["library"]), str(w["name"]), bool(w["current"]))
            for w in self.value.get("watch") or []
        ]
        first = "first_run_on" not in self.value
        self.value.setdefault("first_run_on", self.today.isoformat())
        state = self.value.setdefault("state", {})
        backfill = self.value.setdefault("backfill", {})
        for s in out:
            if refreshed or (s.library not in state and s.library not in backfill):
                ensure_session(self.ctx.conn, s)  # once a day: the row stays
            if s.library in state or s.library in backfill:
                continue
            backfill[s.library] = {}  # first seen: its history is read silently
            if not first:
                self.ctx.counts["new_sessions"] += 1
        return out

    def _covering(self) -> set[str]:
        cur = self.ctx.conn.cursor()
        cur.execute(
            "select identifier from core.sessions where jurisdiction_id = %s"
            " and start_date <= %s and (end_date is null or end_date >= %s)",
            (GA, self.today, self.today),
        )
        out = {str(r[0]) for r in cur.fetchall()}
        self.ctx.conn.commit()
        return out

    # -- bills ------------------------------------------------------------------------------

    def sweep(self, s: p.GaSession, state: dict[str, Any], *, full: bool) -> dict[int, p.Row]:
        """Every changed row of the session's search pages (every row with `full`)."""
        pages: dict[str, str] = state.setdefault("pages", {})
        rows: dict[int, p.Row] = {}
        for page in range(MAX_PAGES):
            body = self.search_page(s, page, None if full else pages.get(str(page)))
            if body is None:
                self.ctx.counts["pages_unchanged"] += 1
                continue
            found = p.parse_search(body)
            if not found:
                for old in [k for k in pages if int(k) >= page]:
                    pages.pop(old)
                break
            pages[str(page)] = _sha(body)
            rows.update((r.legislation_id, r) for r in found)
        else:
            raise api.ShapeChanged(f"search: more than {MAX_PAGES} pages")
        self._note_recent(state, rows)
        return rows

    def _note_recent(self, state: dict[str, Any], rows: dict[int, p.Row]) -> None:
        """Keep `recent` to the bills whose status moved in the last RECHECK_DAYS days. A bill's
        row changes when its status does, so a changed page shows every such bill."""
        since = self.today - timedelta(days=RECHECK_DAYS)
        recent: dict[str, str] = state.setdefault("recent", {})
        for lid, r in rows.items():
            if r.status_on is not None and r.status_on >= since:
                recent[str(lid)] = r.status_on.isoformat()
        for k in [k for k, v in recent.items() if date.fromisoformat(v) < since]:
            recent.pop(k)

    def commit_bill(self, s: p.GaSession, lid: int, kind: RunKind) -> bool:
        """Fetch, store, parse and commit one bill. False when it failed (logged)."""
        ref = f"{s.library}/{lid}"
        try:
            body, raw_id = self.get(
                "detail", SOURCE, f"{s.library}/detail/{lid}", api.detail_url(lid)
            )
            self.ctx.counts["details"] += 1
            detail = p.parse_detail(body)
            result = commit_snapshot(
                self.ctx.conn,
                detail.snapshot,
                run_id=self.ctx.run_id,
                run_kind=kind,
                raw_object_id=raw_id,
                timezone=TZ,
            )
        except Exception as e:  # one bad bill must not stop the run
            self.ctx.conn.rollback()
            self.ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
            return False
        self.ctx.counts["changed" if result.changed else "unchanged"] += 1
        self.ctx.counts["events"] += result.recorded
        return True

    def bills(
        self,
        s: p.GaSession,
        state: dict[str, Any],
        todo: dict[int, str | None],
        kind: RunKind,
        *,
        keep_failed: bool = True,
    ) -> None:
        """Commit these bills (id -> new marker). A bill done takes its marker; a failed one
        goes to the retry list (with `keep_failed`; a rotated bill is only logged)."""
        markers: dict[str, str] = state.setdefault("markers", {})
        retry: dict[str, dict[str, Any]] = state.setdefault("retry", {})
        for lid, marker in sorted(todo.items()):
            entry = retry.get(str(lid))
            silent = kind == "backfill" or bool(entry and entry.get("backfill"))
            if self.commit_bill(s, lid, "backfill" if silent else kind):
                retry.pop(str(lid), None)
                if marker is not None:
                    markers[str(lid)] = marker
                continue
            if not keep_failed:
                continue
            attempts = int((entry or {}).get("attempts", 0)) + 1
            if attempts >= MAX_ATTEMPTS:
                retry.pop(str(lid), None)
                self.ctx.errors.append({"ref": f"{s.library}/{lid}", "error": "gave up"})
                if marker is not None:
                    markers[str(lid)] = marker  # read again only when its row changes
            else:
                retry[str(lid)] = {"attempts": attempts, "backfill": silent}

    # -- roll calls -------------------------------------------------------------------------

    def vote_lists(
        self, s: p.GaSession, state: dict[str, Any], *, full: bool
    ) -> dict[int, tuple[p.ListedVote, str]]:
        """The roll calls of each chamber's list (id -> the listed vote, its chamber id), when
        the list changed or with `full`."""
        lists: dict[str, str] = state.setdefault("lists", {})
        out: dict[int, tuple[p.ListedVote, str]] = {}
        for chamber, (number, chamber_id) in CHAMBERS.items():
            part = fast.get_part(self.ctx.client, "votes", api.vote_list_url(number, s.id))
            if not full and lists.get(chamber) == part.sha256.hex():
                self.ctx.counts["vote_lists_unchanged"] += 1
                continue
            ref = RawRef(p.VOTES_SOURCE, f"{s.library}/votes/{chamber}")
            self.ctx.sink(RawObject(ref, (part,)))
            lists[chamber] = part.sha256.hex()
            for v in p.parse_vote_list(part.body):
                out[v.id] = (v, chamber_id)
        return out

    def members(self) -> list[Member]:
        if self._members is None:
            self._members = members(self.ctx.conn)
        return self._members

    def stored(self, url: str) -> tuple[bytes, int] | None:
        """The body and raw_objects id of this URL's newest HTTP 200 in the last REUSE_DAYS, read
        back from the raw store and checked against its SHA-256. None when there is none."""
        cur = self.ctx.conn.cursor()
        cur.execute(
            "select id, sha256, object_key from ingest.raw_objects where source = %s"
            " and url = %s and http_status = 200 and fetched_at > %s"
            " order by fetched_at desc limit 1",
            (p.VOTES_SOURCE, url, self.now - timedelta(days=REUSE_DAYS)),
        )
        row = cur.fetchone()
        self.ctx.conn.commit()
        if row is None:
            return None
        try:
            body = self.ctx.store.get(str(row[2]))
        except Exception:  # missing from the store: fetch it again
            return None
        return (body, int(row[0])) if hashlib.sha256(body).digest() == bytes(row[1]) else None

    def commit_vote(
        self,
        s: p.GaSession,
        listed: p.ListedVote,
        chamber_id: str,
        kind: RunKind,
        *,
        reuse: bool = False,
    ) -> str:
        """One roll call on each measure it names: 'done', 'no_measure' (an attendance call),
        or 'no_bill' (a measure core does not hold yet; the others are written). With `reuse`
        (a retry), a stored copy of the roll call is read back in place of a fetch."""
        url = api.vote_detail_url(listed.id)
        held = self.stored(url) if reuse else None
        if held is not None:
            body, raw_id = held
            self.ctx.counts["vote_details_reused"] += 1
        else:
            body, raw_id = self.get("vote", p.VOTES_SOURCE, f"{s.library}/vote/{listed.id}", url)
            self.ctx.counts["vote_details"] += 1
        roll = p.parse_vote_detail(body)
        if not roll.measures:
            return "no_measure"
        on = listed.voted_at.date()
        casts = [
            (name, pos, member, match_cast(self.members(), name, chamber_id, on))
            for name, pos, member in roll.casts
        ]
        twice = Counter(c[3] for c in casts if c[3])
        casts = [(n, pos, m, pid if pid and twice[pid] == 1 else None) for n, pos, m, pid in casts]
        self.ctx.counts["casts_unlinked"] += sum(1 for c in casts if c[3] is None)
        outcome = "done"
        for measure in roll.measures:
            identifier = p.session_identifier(measure.library)
            if identifier is None:
                raise api.ShapeChanged(f"vote {listed.id}: library {measure.library!r}")
            vote = p.vote_snap(listed, chamber_id, measure.library, measure, casts)
            if counts_match(vote) is False:
                self.ctx.counts["counts_mismatch"] += 1
            if vote.source_key in self._stored_votes(vote.source_key):
                continue
            done = commit_bill_votes(
                self.ctx.conn,
                [vote],
                source=p.VOTES_SOURCE,
                jurisdiction_id=GA,
                session_identifier=identifier,
                bill_type=measure.bill_type,
                base_number=measure.number,
                run_id=self.ctx.run_id,
                run_kind=kind,
                raw_object_id=raw_id,
            )
            if done is None:
                outcome = "no_bill"
                continue
            self.ctx.counts["votes_written"] += done.written
            self.ctx.counts["events"] += done.recorded
        return outcome

    def _stored_votes(self, key: str) -> set[str]:
        cur = self.ctx.conn.cursor()
        cur.execute("select source_key from core.votes where source_key = %s", (key,))
        out = {str(r[0]) for r in cur.fetchall()}
        self.ctx.conn.commit()
        return out

    def votes(
        self,
        s: p.GaSession,
        state: dict[str, Any],
        todo: list[tuple[p.ListedVote, str]],
        kind: RunKind,
    ) -> None:
        done: set[int] = set(state.get("done") or [])
        retry: dict[str, dict[str, Any]] = state.setdefault("vote_retry", {})
        for listed, chamber_id in sorted(todo, key=lambda t: t[0].id):
            entry = retry.get(str(listed.id))
            silent = kind == "backfill" or bool(entry and entry.get("backfill"))
            try:
                outcome = self.commit_vote(
                    s, listed, chamber_id, "backfill" if silent else kind, reuse=entry is not None
                )
            except Exception as e:
                self.ctx.conn.rollback()
                self.ctx.errors.append(
                    {"ref": f"{s.library}/vote/{listed.id}", "error": f"{type(e).__name__}: {e}"}
                )
                outcome = "failed"
            if outcome in ("done", "no_measure"):
                self.ctx.counts["roll_calls_" + outcome] += 1
                done.add(listed.id)
                retry.pop(str(listed.id), None)
                continue
            self.ctx.counts["roll_calls_" + outcome] += 1
            attempts = int((entry or {}).get("attempts", 0)) + 1
            cap = MAX_NO_BILL if outcome == "no_bill" else MAX_ATTEMPTS
            if attempts >= cap:
                retry.pop(str(listed.id), None)
                done.add(listed.id)
                self.ctx.errors.append(
                    {"ref": f"{s.library}/vote/{listed.id}", "error": f"gave up ({outcome})"}
                )
            else:
                retry[str(listed.id)] = {
                    "attempts": attempts,
                    "backfill": silent,
                    "chamber": chamber_id,
                    "listed": _listed_value(listed),
                }
        state["done"] = sorted(done)

    # -- the backfill -----------------------------------------------------------------------

    def backfill(self, s: p.GaSession) -> bool:
        """Go on with the session's backfill. True when it is done."""
        progress: dict[str, Any] = self.value["backfill"][s.library]
        state: dict[str, Any] = progress.setdefault("state", {})
        if "pending" not in progress:
            rows = self.sweep(s, state, full=True)
            progress["pending"] = {str(k): r.marker for k, r in sorted(rows.items())}
            listed = self.vote_lists(s, state, full=True)
            progress["votes_pending"] = {
                str(k): {"chamber": c, "listed": _listed_value(v)}
                for k, (v, c) in sorted(listed.items())
            }
            self.save()
        pending: dict[str, str] = progress["pending"]
        while pending and self.budget > 0:
            chunk = dict(list(pending.items())[: min(BACKFILL_CHUNK, self.budget)])
            self.bills(s, state, {int(k): v for k, v in chunk.items()}, "backfill")
            for k in chunk:
                pending.pop(k)
            self.budget -= len(chunk)
            self.save()
        votes: dict[str, dict[str, Any]] = progress["votes_pending"]
        while not pending and votes and self.budget > 0:
            batch = dict(list(votes.items())[: min(BACKFILL_CHUNK, self.budget)])
            todo = [(_listed(v["listed"]), str(v["chamber"])) for v in batch.values()]
            self.votes(s, state, todo, "backfill")
            for k in batch:
                votes.pop(k)
            self.budget -= len(batch)
            self.save()
        if pending or votes:
            self.ctx.counts["backfill_left"] += len(pending) + len(votes)
            return False
        state["swept_at"] = self.now.isoformat()
        self.value["state"][s.library] = state
        self.value["backfill"].pop(s.library)
        self.save()
        return True

    # -- the live poll ----------------------------------------------------------------------

    def poll(self, s: p.GaSession) -> None:
        state: dict[str, Any] = self.value["state"][s.library]
        swept = state.get("swept_at")
        every = SWEEP_EVERY if self.ctx.session else SWEEP_IDLE - fast.slack(SWEEP_IDLE)
        if swept is None or self.now - datetime.fromisoformat(swept) >= every:
            self.poll_bills(s, state)
            state["swept_at"] = self.now.isoformat()
        else:
            self.ctx.counts["sweeps_skipped"] += 1
        self.poll_votes(s, state)
        self.save()

    def poll_bills(self, s: p.GaSession, state: dict[str, Any]) -> None:
        """Queue the bills whose row changed, then commit at most BILLS_PER_RUN of the queue
        (oldest first), at most RETRY_PER_RUN failed bills, and the rotation."""
        state.pop("rechecked_on", None)  # the daily recheck of decision 0309, now the rotation
        rows = self.sweep(s, state, full="recent" not in state)
        markers: dict[str, str] = state.setdefault("markers", {})
        queue: dict[str, str | None] = state.setdefault("queue", {})
        for lid, r in sorted(rows.items()):
            if markers.get(str(lid)) != r.marker:
                queue.pop(str(lid), None)
                queue[str(lid)] = r.marker  # the newest marker, at the back of the queue
        todo: dict[int, str | None] = {int(k): queue[k] for k in list(queue)[:BILLS_PER_RUN]}
        self.ctx.counts["bills_queued"] += len(queue) - len(todo)
        retry: dict[str, dict[str, Any]] = state.get("retry") or {}
        waiting = sorted(
            (int(e.get("attempts", 0)), int(k)) for k, e in retry.items() if int(k) not in todo
        )
        for _, lid in waiting[:RETRY_PER_RUN]:
            todo[lid] = None
        self.ctx.counts["retries_waiting"] += max(0, len(waiting) - RETRY_PER_RUN)
        self.ctx.counts["bills"] += len(todo)
        self.bills(s, state, todo, "live")
        for lid in todo:
            queue.pop(str(lid), None)  # done, or in the retry list
        self.rotation(s, state, set(todo) | {int(k) for k in queue} | {int(k) for k in retry})

    def rotation(self, s: p.GaSession, state: dict[str, Any], skip: set[int]) -> None:
        """Read again the next few bills after `rotated`: from the recently moved ones while
        there are any, else from every bill of the session. A bill read this way is committed
        as live, so a change its row did not show raises its events; a failure is only logged,
        and the next turn of the rotation reads it again."""
        size = self.rotate
        if size is None and self.ctx.session:
            size = ROTATE_IN_SESSION
        elif size is None:
            # Out of session, once an Eastern day (K-419): the other sweeps read changed rows only.
            first = state.get("rotated_on") != self.today.isoformat()
            size = ROTATE_OUT_OF_SESSION if first else 0
            state["rotated_on"] = self.today.isoformat()
        pool = sorted(int(k) for k in state.get("recent") or {}) or sorted(
            int(k) for k in state.get("markers") or {}
        )
        pool = [lid for lid in pool if lid not in skip]
        if size <= 0 or not pool:
            return
        after = int(state.get("rotated") or 0)
        ordered = [lid for lid in pool if lid > after] + [lid for lid in pool if lid <= after]
        picked = ordered[:size]
        state["rotated"] = picked[-1]
        self.ctx.counts["bills_rotated"] += len(picked)
        self.bills(s, state, dict.fromkeys(picked), "live", keep_failed=False)

    def poll_votes(self, s: p.GaSession, state: dict[str, Any]) -> None:
        listed = self.vote_lists(s, state, full=False)
        done = set(state.get("done") or [])
        new = [(v, c) for vid, (v, c) in listed.items() if vid not in done]
        for vid, entry in (state.get("vote_retry") or {}).items():
            if int(vid) not in listed:
                new.append((_listed(entry["listed"]), str(entry["chamber"])))
        new = [(v, c) for v, c in new if not any(v.id == w.id for w, _ in new if w is not v)]
        self.ctx.counts["roll_calls"] += len(new)
        self.votes(s, state, new, "live")

    def save(self) -> None:
        self.value["checked_at"] = self.now.isoformat()
        save_cursor(self.ctx.conn, SOURCE, GA, Cursor(self.value))
        self.ctx.conn.commit()


def _listed_value(v: p.ListedVote) -> dict[str, Any]:
    return {"id": v.id, "caption": v.caption, "at": v.voted_at.isoformat(), "counts": v.counts}


def _listed(value: dict[str, Any]) -> p.ListedVote:
    return p.ListedVote(
        int(value["id"]),
        str(value["caption"]),
        datetime.fromisoformat(value["at"]),
        {str(k): int(n) for k, n in value["counts"].items()},
    )


class VotesProbe:
    """The cheap check of poll mode (K-762, decision 0726): each watched session's two vote
    lists, compared by roll call id. The runner already derives the site's bearer token in code,
    so the probe reuses one `api.GeorgiaClient` across probes: its token is kept until a call
    answers 401, exactly as a run keeps it. Only the two vote lists are read (cheap GETs); a
    status change waits for the search sweep as it does today. No token ever reaches an error:
    a refusal is reported by its public URL and status."""

    def __init__(self) -> None:
        self.sessions: tuple[tuple[int, str], ...] = ()
        self.seen: dict[tuple[int, int], tuple[int, ...]] = {}
        self.georgia: api.GeorgiaClient | None = None

    def note(self, sessions: Iterable[tuple[int, str]]) -> None:
        self.sessions = tuple(sorted(set(sessions)))

    def __call__(self, client: Any) -> bool:
        if not self.sessions:
            return False
        if self.georgia is None:
            self.georgia = api.GeorgiaClient(client)
        changed = False
        for session_id, _library in self.sessions:
            for chamber in (api.HOUSE, api.SENATE):
                url = api.vote_list_url(chamber, session_id)
                resp = self.georgia.get(url)
                if resp.status != 200:
                    raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
                ids = tuple(sorted(v.id for v in p.parse_vote_list(resp.body)))
                key = (session_id, chamber)
                before = self.seen.get(key)
                self.seen[key] = ids
                if before is not None and before != ids:
                    changed = True
        return changed


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    rotate: int | None = None,
    note: Callable[[Iterable[tuple[int, str]]], None] | None = None,
) -> RunResult | None:
    """One cron start. Returns None when no run is due (out of session, checked today).
    `rotate` sets how many bills each sweep reads again in rotation (None: ROTATE_IN_SESSION,
    or ROTATE_OUT_OF_SESSION on the day's first sweep out of session)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    ensure_state(conn, "ga")
    conn.commit()
    value: dict[str, Any] = dict(load_cursor(conn, SOURCE, GA).value)
    session = fast.in_session(conn, GA, today)
    backfill_open = bool(value.get("backfill")) or not value.get("state")
    if not fast.is_due(
        has_cursor=bool(value),
        backfill_open=backfill_open and bool(value),
        checked_at=value.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("ga-legis"),
    ):
        return None
    kind: RunKind = "backfill" if backfill_open else "live"
    georgia = api.GeorgiaClient(client)

    def work(ctx: RunContext) -> None:
        runner = Runner(ctx, value, now, rotate)
        watched = runner.sessions()
        if note is not None:
            note((s.id, s.library) for s in watched)
        try:
            for s in watched:
                if s.library in (value.get("backfill") or {}):
                    runner.backfill(s)
            if kind == "live":
                for s in watched:
                    if s.library in (value.get("state") or {}):
                        runner.poll(s)
            runner.save()
        finally:
            ctx.counts["token_calls"] = georgia.tokens

    return fast.run_cycle(
        conn,
        CountingClient(georgia),
        store,
        source=SOURCE,
        jurisdiction_id=GA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def _with_hearings(conn: Any, client: Any, store: Any, result: Any) -> Any:
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


def main(argv: list[str]) -> int:
    probe = VotesProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        run=lambda conn, client, store: _with_hearings(
            conn, client, store, run_live(conn, client, store, note=probe.note)
        ),
        probe=probe,
        jurisdiction_id=GA,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
