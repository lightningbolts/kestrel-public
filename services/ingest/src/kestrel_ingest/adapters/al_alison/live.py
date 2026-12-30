"""The Alabama live runner on ALISON (K-120, decision 0236; K-400, 0459; K-432, 0490).

    python -m kestrel_ingest.adapters.al_alison.live
    python -m kestrel_ingest.adapters.al_alison.live --backfill 2026RS

Cron starts it every 2 minutes (decision 0149, section 1). While a dated Alabama session covers
today it polls at every start; otherwise once a day. ALISON lives at alaleg.gov since 2026-11-30.
It is read from two APIs there (decision 0490): the Legislature's documented REST API (`rest`)
for the sessions, the bill list, each bill's own fields, the meetings and the agendas; and the
site's GraphQL API (`queries`, with the header the site's own pages send, decision 0459) only
for what REST lacks: the change list, and each bill's history rows, roll call votes and
sponsor ids.

**The change list.** For each session it watches (REST's current session, any session not ended
that starts after today, and any session whose dates cover today), one `alChanges` query
returns the bills with an action dated since yesterday, with their history rows, and the bills
added since the highest instrument id seen. Then REST's `/meetings` gives the synced meetings
from today on and `/agendas` the bills on their agendas; each is skipped when its bytes match
the last poll's. A bill is fetched again when its history rows since yesterday differ from the
last poll's (an added, edited, or removed row), when it is new, or when it is newly on an agenda
or its meeting moved. Once a day the change list reaches back to the session's start instead,
so a row entered late under an older date is still found, and REST's session list is read too:
a bill whose own fields (title, text links, act number) changed with no history row to say so
is fetched again when its fields digest moves. The bills come `PAGE` at a time in id
order: the first page with `alChanges`, the rest with `alHistories`, until the run holds all
`count` of them (K-268). The new bills come the same way (K-313, decision 0386): every GraphQL
list is read through `Runner.pages`. The backfill's bill list is REST's session list.

**The bills.** Changed bills are fetched 50 at a time with `alBillParts`: the bill's sponsors,
every history row and every roll call's votes. Their own fields come from REST: one GET each,
or the session's whole list when the run reads more than `BULK_AT` of them. A bill REST does
not hold yet (204) is fetched again next run. Their hearings come from the agendas of the
upcoming meetings the run read (a backfill reads them once, when it first needs them). Each bill
is committed through the normalizer (`pipeline.commit`), which writes its actions, stage,
versions, sponsors and hearings and records the events. Each roll call a history row names that
core does not hold yet is written with `commit_bill_votes` from the same response, which is
stored once more under the roll calls' own raw source, `al-alison-votes`: Alabama's roll call
source in `pipeline.precedence` (decision 0095), and the payload the recount reads.

**Sponsors** (K-347, decision 0418). Each bill names its prime sponsor and cosponsors with
their ALISON member ids, names and chambers; each bill stores its prime sponsor and one
cosponsor per id. A cosponsor ALISON gives no name for is counted (`cosponsors_unknown`), not
stored.

**A session read again** (`--backfill <session>`, K-347). The bills of one ALISON session (by
its abbreviation, watched or not) are read again as a `backfill` run: what they gain, such as
the cosponsors K-347 added, is written with no events and no deliveries (rule 5), and a watched
session's change digests move with it, so the next live poll sees no change for those bills.
The cursor keeps its place (`reload`): a stopped run, or cron's next start, goes on with it as
a backfill until every bill is read. A change ALISON made to one of those bills since the last
live poll is written silently too, so run it out of session or when the session is quiet.

**A member counted and not listed** (K-361, decision 0432). A roll call whose tally counts a
member its list leaves out is written with that member's cast when the later roll calls core
holds prove who it is (`parse.fill_unlisted`). `--recount <session> [--dry-run]` fills the stored
roll calls of a session the same way, from their stored responses, as a backfill
(`recount`).

**Raw first** (rule 3): every GraphQL request, the headers sent and the response, and every REST
answer (its URL says what was asked), are stored before the response is parsed. A list whose
bytes match the last poll's is not stored again (rule 4).

**The first run** (no cursor) is a backfill: every bill of each watched session, with no events
and no deliveries (rule 5). It saves its place after each batch, so a stopped run resumes. A
session first seen later is backfilled the same way, unless it started after this adapter's
first run: then all of it is news and it is read live. A cursor saved before the move loads as
it is, and the next start goes on live (decision 0459). An answer of an unknown shape from
either API stops the run with `ShapeChanged` (decision 0149, section 1, rule 9).
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from typing import Any, NamedTuple
from urllib.parse import urlencode

from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.adapters.al_alison import queries as q
from kestrel_ingest.adapters.al_alison import recount, rest
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_bill_votes, commit_snapshot, counts_match
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

SOURCE, AL, TZ = p.SOURCE, p.AL, p.TZ
BATCH = 50  # bills per alBillParts request
# A run that reads more bills of a session than this takes their fields from the session's whole
# REST list (one request, about 3 MB in a regular session) instead of one GET each (decision 0490).
BULK_AT = 40
LOOKBACK = timedelta(days=1)  # the change list reads history rows dated since yesterday
SESSIONS_EVERY = timedelta(hours=1)  # how often the session list is read again
FULL_SINCE = "1900-01-01"  # the daily sweep's history date: the session's every row
BACKFILL_TRIES = 3  # backfill runs a failing bill is tried before the session goes live
PAGE = 1000  # rows per page of every paged list (K-268, K-313); the most the API gives
PAGE_TRIES = 3  # passes over the pages while their count moves under them


def _session(value: Mapping[str, Any]) -> p.AlSession:
    return p.AlSession(
        abbreviation=value["abbreviation"],
        identifier=value["identifier"],
        name=value["name"],
        kind=value["kind"],
        start=date.fromisoformat(value["start"]) if value.get("start") else None,
        end=date.fromisoformat(value["end"]) if value.get("end") else None,
        current=bool(value.get("current")),
        prefile=bool(value.get("prefile")),
    )


def _session_value(s: p.AlSession) -> dict[str, Any]:
    out = asdict(s)
    out["start"] = s.start.isoformat() if s.start else None
    out["end"] = s.end.isoformat() if s.end else None
    return out


def ensure_session(conn: Any, s: p.AlSession) -> None:
    """The core.sessions row the bills belong to. Open States may have made it first, with the
    same identifier; then it is left as it is."""
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, %s, true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (AL, s.identifier, s.name, s.kind, s.start, s.end),
    )
    conn.commit()


class Got(NamedTuple):
    """One stored answer: its body, the raw ids of its parts, and the parts."""

    body: bytes
    ids: dict[str, int]
    parts: tuple[RawPart, ...]


class VotesRaw:
    """An `alBills` answer stored once more under `al-alison-votes`, the roll calls' own raw
    source (decision 0236), the first time one of its roll calls is written: the votes then
    point at a raw object of their own source, as they did when `alRollCall` fetched them."""

    def __init__(self, runner: Runner, key: str, parts: tuple[RawPart, ...]) -> None:
        self.runner, self.key, self.parts = runner, key, parts
        self.id: int | None = None

    def response_id(self) -> int:
        if self.id is None:
            ref = RawRef(p.VOTES_SOURCE, self.key)
            self.id = self.runner.ctx.sink(RawObject(ref, self.parts))["response"]
        return self.id


class Runner:
    """One run's work over the cursor `value`, which it updates in place."""

    def __init__(self, ctx: RunContext, value: dict[str, Any], now: datetime) -> None:
        self.ctx = ctx
        self.value = value
        self.now = now
        self.today = ctx.today
        self.sessions: dict[str, p.AlSession] = {
            s["abbreviation"]: _session(s) for s in value.get("watch") or []
        }
        # The upcoming meetings and their agenda items, for the bills' hearings: the live poll
        # reads them; a backfill reads them once, when it first needs them (`load_hearings`).
        self.meetings: dict[str, p.Meeting] = {}
        self.items: list[p.AgendaItem] = []
        self.hearings_loaded = False
        # Each session's whole REST instrument list, read at most once a run (decision 0490).
        self.lists: dict[str, dict[str, dict[str, Any]]] = {}

    # -- requests ---------------------------------------------------------------------------

    def query(
        self,
        operation: str,
        variables: dict[str, Any],
        key: str,
        *,
        source: str = SOURCE,
        skip_sha: str | None = None,
    ) -> Got | None:
        """Post one query and store it raw: the request, the headers sent and the response. With
        `skip_sha`, a response with those bytes is the same as the last one: nothing is stored
        and None comes back."""
        parts = q.post(self.ctx.client, operation, variables)
        response = parts[-1]
        self.ctx.counts["fetched"] += 1
        if skip_sha is not None and response.sha256.hex() == skip_sha:
            return None
        ids = self.ctx.sink(RawObject(RawRef(source, key), parts))
        return Got(response.body, ids, parts)

    def get(self, path: str, key: str, *, skip_sha: str | None = None) -> Got | None:
        """One GET of the REST API (decision 0490), stored raw before it is parsed (rule 3). With
        `skip_sha`, a response with those bytes is the same as the last one: nothing is stored
        and None comes back. A 204 (no such instrument) is stored too, and gives an empty body."""
        part = rest.get(self.ctx.client, path)
        self.ctx.counts["fetched"] += 1
        if skip_sha is not None and part.sha256.hex() == skip_sha:
            return None
        ids = self.ctx.sink(RawObject(RawRef(SOURCE, key), (part,)))
        return Got(part.body if part.http_status == 200 else b"", ids, (part,))

    def session_list(self, s: p.AlSession) -> dict[str, dict[str, Any]]:
        """Every instrument of the session from REST, by number: read once a run."""
        if s.abbreviation not in self.lists:
            got = self.get(
                rest.session_path(s.abbreviation), f"{s.abbreviation}/instruments/{self.today}"
            )
            assert got is not None
            self.lists[s.abbreviation] = rest.parse_instruments(got.body, s.abbreviation)
        return self.lists[s.abbreviation]

    def bill_fields(
        self, s: p.AlSession, numbers: list[str], total: int
    ) -> dict[str, dict[str, Any]]:
        """The REST fields of the given bills, by number: from the session's whole list when the
        run has it or reads more than `BULK_AT` bills, else one GET each. A bill REST does not
        hold is left out."""
        if s.abbreviation in self.lists or total > BULK_AT:
            listed = self.session_list(s)
            return {n: listed[n] for n in numbers if n in listed}
        out: dict[str, dict[str, Any]] = {}
        for number in numbers:
            got = self.get(
                rest.instrument_path(s.abbreviation, number),
                f"{s.abbreviation}/instrument/{number}",
            )
            assert got is not None
            if got.body:
                out[number] = rest.parse_instrument(got.body, s.abbreviation, number)
        return out

    # -- sessions ---------------------------------------------------------------------------

    def refresh_sessions(self) -> None:
        at = self.value.get("sessions_at")
        if at and self.now - datetime.fromisoformat(at) < SESSIONS_EVERY and self.sessions:
            return
        got = self.get(rest.sessions_path(), f"sessions/{self.today}")
        assert got is not None
        found = p.watched(rest.parse_sessions(got.body, self.today), self.today)
        first_run = "first_run_on" not in self.value
        self.value.setdefault("first_run_on", self.today.isoformat())
        state: dict[str, Any] = self.value.setdefault("state", {})
        backfill: dict[str, Any] = self.value.setdefault("backfill", {})
        for s in found:
            ensure_session(self.ctx.conn, s)
            if s.abbreviation in state or s.abbreviation in backfill:
                continue
            if first_run:
                backfill[s.abbreviation] = {}
            else:
                state[s.abbreviation] = {}  # it appeared after our first run: all of it is news
        self.sessions = {s.abbreviation: s for s in found}
        self.value["watch"] = [_session_value(s) for s in found]
        self.value["sessions_at"] = self.now.isoformat()

    # -- bills ------------------------------------------------------------------------------

    def _stored_vote(self, key: str) -> bool:
        cur = self.ctx.conn.cursor()
        cur.execute("select 1 from core.votes where source_key = %s", (key,))
        found = cur.fetchone() is not None
        self.ctx.conn.commit()
        return found

    def _stored_primary(self, s: p.AlSession, number: str) -> str | None:
        """The bill's stored prime sponsor name from this source, if any (decision 0459)."""
        cur = self.ctx.conn.cursor()
        cur.execute(
            "select sp.name_raw from core.bill_source_ids i"
            " join core.bill_sponsors sp on sp.bill_id = i.bill_id"
            " where i.source = %s and i.source_key = %s and sp.kind = 'primary'"
            " and sp.removed_on is null order by sp.ordinal limit 1",
            (SOURCE, p.source_key(s.abbreviation, number)),
        )
        row = cur.fetchone()
        self.ctx.conn.commit()
        return str(row[0]) if row else None

    def load_hearings(self) -> None:
        """The upcoming meetings and their agendas, for a backfill's bills (decision 0459). The
        live poll reads them itself; this reads them once a run, and keeps no cursor state."""
        if self.hearings_loaded:
            return
        self.hearings_loaded = True
        self.meetings = self.read_meetings(live=False)
        if self.meetings:
            got = self.get(rest.AGENDAS_PATH, f"agenda/{self.today}/backfill")
            assert got is not None
            self.items = rest.parse_agendas(got.body, self.meetings)

    def read_meetings(self, *, live: bool) -> dict[str, p.Meeting]:
        """The synced meetings from today on, by `linxId`, from REST's `/meetings` (decision
        0490). The live poll skips an answer equal to its last one and keeps that one's
        meetings."""
        last = self.value.get("meetings_sha") if live else None
        got = self.get(rest.MEETINGS_PATH, f"meetings/{self.today}", skip_sha=last)
        if got is None:
            self.ctx.counts["unchanged_meetings"] += 1
            since = rest.midnight(self.today)
            kept = (_meeting(m) for m in self.value.get("meetings_seen") or [])
            return {m.id: m for m in kept if m.starts_at >= since}
        found = rest.parse_meetings(got.body, self.today)
        if live:
            self.value["meetings_sha"] = _sha(got.body)
            self.value["meetings_seen"] = [_meeting_value(m) for m in found.meetings]
        return {m.id: m for m in found.meetings}

    def fetch_bills(
        self,
        s: p.AlSession,
        numbers: list[str],
        kind: RunKind,
        state: dict[str, Any],
        progress: dict[str, Any] | None = None,
    ) -> set[str]:
        """Fetch and commit the bills, `BATCH` to a request. Returns the numbers done; a bill
        that failed is logged and left out, so the caller reads it again. A backfill keeps its
        place in `progress` (the session's backfill entry by default)."""
        done: set[str] = set()
        for i in range(0, len(numbers), BATCH):
            chunk = sorted(numbers[i : i + BATCH])
            got = self.query(
                "alBillParts",
                {"session": s.abbreviation, "bills": chunk},
                f"{s.abbreviation}/bills/{chunk[0]}-{chunk[-1]}",
            )
            assert got is not None
            batch = p.parse_bills(got.body)
            fields = self.bill_fields(s, [n for n in chunk if n in batch.instruments], len(numbers))
            if kind == "backfill":
                self.load_hearings()
            batch.agenda.update(p.agenda_by_bill(self.items, s.abbreviation))
            meetings = self.meetings
            votes = VotesRaw(self, f"{s.abbreviation}/votes/{chunk[0]}-{chunk[-1]}", got.parts)
            for number in chunk:
                parts = batch.instruments.get(number)
                if parts is None:  # ALISON no longer lists it
                    self.ctx.counts["bills_missing"] += 1
                    done.add(number)
                    continue
                row = fields.get(number)
                if row is None:  # REST does not hold it (yet): read it again next run
                    self.ctx.counts["bills_missing_rest"] += 1
                    continue
                instrument = rest.merge(row, parts)
                p.check_instrument(instrument)
                state.setdefault("fields", {})[number] = rest.fields_digest(row)
                bill = p.is_bill(instrument)
                if not bill:  # a Senate confirmation and the like (decision 0285)
                    self.ctx.counts["skipped_non_bill"] += 1
                    done.add(number)
                else:
                    try:
                        if self.commit_bill(
                            s, instrument, batch, meetings, kind, got.ids["response"], votes
                        ):
                            done.add(number)
                    except p.ShapeChanged:
                        raise
                    except Exception as e:  # one bad bill must not stop the run
                        self.ctx.conn.rollback()
                        self.ctx.errors.append(
                            {
                                "ref": p.source_key(s.abbreviation, number),
                                "error": f"{type(e).__name__}: {e}",
                            }
                        )
                        continue
                # A skipped instrument keeps its digests too, so the change list does not
                # name it again until its history moves.
                rows = batch.histories.get(number, [])
                full = state.setdefault("full", {})
                full[number] = p.history_digest(rows)
                since = state.get("since")
                if since:
                    window = [r for r in rows if r["calendarDate"] >= since]
                    state.setdefault("window", {})[number] = p.history_digest(window)
                upcoming = sorted(
                    a.meeting_id
                    for a in batch.agenda.get(number, [])
                    if a.meeting_id in meetings and meetings[a.meeting_id].starts_at >= self.now
                )
                agenda = state.setdefault("agenda", {})
                if upcoming and bill:
                    agenda[number] = upcoming
                else:
                    agenda.pop(number, None)
            if kind == "backfill":
                if progress is None:
                    progress = self.value["backfill"][s.abbreviation]
                progress["pending"] = [n for n in progress["pending"] if n not in done]
                self.save()
        return done

    def commit_bill(
        self,
        s: p.AlSession,
        instrument: Mapping[str, Any],
        batch: p.Batch,
        meetings: Mapping[str, p.Meeting],
        kind: RunKind,
        raw_id: int,
        votes: VotesRaw,
    ) -> bool:
        """One bill and its new roll calls. False when a roll call failed: the bill is read
        again next run, and the roll calls it already wrote are not fetched again."""
        number = instrument["instrumentNbr"]
        rows = batch.histories.get(number, [])
        snap = p.bill_snapshot(
            s,
            instrument,
            rows,
            batch.agenda.get(number, []),
            meetings,
            self.today,
            self._stored_primary(s, number),
        )
        unknown = p.unknown_cosponsors(instrument)
        if unknown:
            self.ctx.counts["cosponsors_unknown"] += len(unknown)
        result = commit_snapshot(
            self.ctx.conn,
            snap,
            run_id=self.ctx.run_id,
            run_kind=kind,
            raw_object_id=raw_id,
            timezone=TZ,
        )
        self.ctx.counts["changed" if result.changed else "unchanged"] += 1
        self.ctx.counts["events"] += result.recorded
        ok = True
        for row in p.roll_call_rows(rows):
            key = p.vote_key(s.abbreviation, row["body"], int(row["rollCallNbr"]), number)
            if self._stored_vote(key):
                continue
            try:
                self.commit_roll_call(s, row, snap, instrument["instrumentType"], kind, votes)
            except p.ShapeChanged:
                raise
            except Exception as e:
                self.ctx.conn.rollback()
                self.ctx.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
                ok = False
        return ok

    def commit_roll_call(
        self,
        s: p.AlSession,
        row: Mapping[str, Any],
        snap: Any,
        instrument_type: str,
        kind: RunKind,
        votes: VotesRaw,
    ) -> None:
        """One roll call, from its history row's `voteSummary` (decision 0459)."""
        roll = p.roll_of(row)
        if roll is None:
            self.ctx.counts["roll_calls_missing"] += 1
            return
        vote = p.vote_snap(s.abbreviation, row, roll, instrument_type)
        if counts_match(vote) is False:
            # A member counted and not listed, named by the later roll calls core holds (K-361).
            cur = self.ctx.conn.cursor()
            later = recount.last_listed(cur, s.abbreviation, str(row["body"]))
            self.ctx.conn.commit()
            full = p.fill_unlisted(roll, int(row["rollCallNbr"]), later)
            if full != roll:
                self.ctx.counts["casts_filled"] += 1
                vote = p.vote_snap(s.abbreviation, row, full, instrument_type)
        if counts_match(vote) is False:
            self.ctx.counts["counts_mismatch"] += 1
        done = commit_bill_votes(
            self.ctx.conn,
            [vote],
            source=p.VOTES_SOURCE,
            jurisdiction_id=AL,
            session_identifier=s.identifier,
            bill_type=snap.bill_type,
            base_number=snap.base_number,
            run_id=self.ctx.run_id,
            run_kind=kind,
            raw_object_id=votes.response_id(),
        )
        if done is None:
            raise RuntimeError(f"{snap.identifier} of {s.identifier} is not in core")
        self.ctx.counts["votes_written"] += done.written
        self.ctx.counts["events"] += done.recorded

    # -- the backfill -----------------------------------------------------------------------

    def backfill(self) -> None:
        for abbr in sorted(self.value.get("backfill") or {}):
            s = self.sessions.get(abbr)
            progress = self.value["backfill"][abbr]
            if s is None:  # no longer watched: drop it
                self.value["backfill"].pop(abbr)
                continue
            state = progress.setdefault("state", {})
            if "pending" not in progress:
                listed = rest.bill_ids(self.session_list(s))
                progress["pending"] = [n for _, n in listed]
                state["max_id"] = _max_id(i for i, _ in listed)
                self.save()
            self.fetch_bills(s, list(progress["pending"]), "backfill", state)
            if progress["pending"]:
                # A bill failed: the next run tries it again, still as a backfill, up to
                # BACKFILL_TRIES runs; then the live poll retries it with the rest.
                progress["tries"] = int(progress.get("tries", 0)) + 1
                if progress["tries"] < BACKFILL_TRIES:
                    continue
                state["retry"] = sorted(progress["pending"])
            self.value.setdefault("state", {})[abbr] = state
            self.value["backfill"].pop(abbr)
            self.save()

    def session_named(self, abbr: str) -> p.AlSession | None:
        """A session that is not watched, from ALISON's session list."""
        got = self.get(rest.sessions_path(), f"sessions/{self.today}/{abbr}")
        assert got is not None
        listed = rest.parse_sessions(got.body, self.today)
        found = next((s for s in listed if s.abbreviation == abbr), None)
        if found is not None:
            ensure_session(self.ctx.conn, found)
        return found

    def reload(self) -> None:
        """Read every bill of each session in `reload` again, as a backfill (K-347). A watched
        session's live state takes the new digests; another session's are thrown away."""
        for abbr in sorted(self.value.get("reload") or {}):
            progress = self.value["reload"][abbr]
            s = self.sessions.get(abbr) or self.session_named(abbr)
            if s is None:
                self.ctx.errors.append({"ref": abbr, "error": "ALISON lists no such session"})
                self.value["reload"].pop(abbr)
                self.save()
                continue
            live_state = (self.value.get("state") or {}).get(abbr)
            state = live_state if live_state is not None else progress.setdefault("state", {})
            if "pending" not in progress:
                progress["pending"] = [n for _, n in rest.bill_ids(self.session_list(s))]
                self.save()
            self.fetch_bills(s, list(progress["pending"]), "backfill", state, progress)
            if progress["pending"]:
                progress["tries"] = int(progress.get("tries", 0)) + 1
                if progress["tries"] < BACKFILL_TRIES:
                    continue
                if live_state is not None:  # the live poll retries them with the rest
                    retry = set(live_state.get("retry") or []) | set(progress["pending"])
                    live_state["retry"] = sorted(retry)
            self.value["reload"].pop(abbr)
            self.save()

    # -- the live poll ----------------------------------------------------------------------

    def poll(self) -> None:
        changed: dict[str, set[str]] = {}
        for abbr, state in sorted((self.value.get("state") or {}).items()):
            s = self.sessions.get(abbr)
            if s is None:
                continue
            state.pop("meetings_seen", None)  # kept per session before K-432
            changed[abbr] = self.changes(s, state)
        self.meetings = self.read_meetings(live=True) if changed else {}
        self.items = self.agenda(self.meetings, changed) if self.meetings else []
        self.hearings_loaded = True
        for abbr, numbers in changed.items():
            state = self.value["state"][abbr]
            todo = sorted(numbers | set(state.get("retry") or []))
            if not todo:
                continue
            done = self.fetch_bills(self.sessions[abbr], todo, "live", state)
            state["retry"] = sorted(set(todo) - done)

    def window(self, state: Mapping[str, Any]) -> tuple[bool, str, str]:
        """The change list's reach (whether it is the daily full sweep), its `since`, and its
        `afterId` (K-762's probe asks the same)."""
        full = state.get("full_on") != self.today.isoformat()
        since = FULL_SINCE if full else (self.today - LOOKBACK).isoformat()
        return full, since, str(state.get("max_id") or "0")

    def changes(self, s: p.AlSession, state: dict[str, Any]) -> set[str]:
        full, since, after_id = self.window(state)
        variables = {
            "session": s.abbreviation,
            "since": since,
            "afterId": after_id,
            "limit": PAGE,
        }
        got = self.query(
            "alChanges",
            variables,
            f"{s.abbreviation}/changes/{since}",
            skip_sha=None if full else state.get("changes_sha"),
        )
        if got is None:
            self.ctx.counts["unchanged_lists"] += 1
            return set()
        body = got.body
        found = p.parse_changes(body, PAGE)
        paged = False
        histories = found.histories(s.abbreviation, since)
        if found.changed_count > len(found.changed_rows):
            paged = True
            histories = self.history_pages(s, since, found.changed_rows, found.changed_count)
        new_bills = found.new_bills
        if found.new_bills_count > len(new_bills):
            paged = True
            listed = self.pages(
                "alNewBills",
                {"session": s.abbreviation, "afterId": after_id},
                f"{s.abbreviation}/new/{after_id}",
                "newBills",
                (found.new_bill_rows, found.new_bills_count),
                "new_bill",
            )
            new_bills = p.bill_ids(listed, "a new bill")
        out: set[str] = set()
        out.update(n for _, n in new_bills)
        window_since = (self.today - LOOKBACK).isoformat()
        rows = p.by_bill(histories)
        if full:
            # Every row of the session: compare whole histories.
            held = state.get("full") or {}
            for number, bill_rows in rows.items():
                if held.get(number) != p.history_digest(bill_rows):
                    out.add(number)
            empty = p.history_digest([])
            out.update(n for n, d in held.items() if n not in rows and d != empty)
            out.update(self.fields_changed(s, state))
            state["full_on"] = self.today.isoformat()
            state.pop("changes_sha", None)
        else:
            held = state.get("window") or {}
            same_window = state.get("since") == since
            for number, bill_rows in rows.items():
                if not same_window or held.get(number) != p.history_digest(bill_rows):
                    out.add(number)
            if same_window:
                out.update(n for n in held if n not in rows)  # a row was taken away
            # Bytes equal to this first page say nothing of the pages after it: a change list
            # with any list paged is read whole every time.
            if paged:
                state.pop("changes_sha", None)
            else:
                state["changes_sha"] = _sha(body)
        state["since"] = window_since
        # Window digests for the bills not fetched now, from what the list showed.
        window = {
            n: p.history_digest([r for r in bill_rows if r["calendarDate"] >= window_since])
            for n, bill_rows in rows.items()
            if any(r["calendarDate"] >= window_since for r in bill_rows)
        }
        state["window"] = {n: d for n, d in window.items() if n not in out}
        if new_bills:
            state["pending_max_id"] = _max_id(i for i, _ in new_bills)
        return out

    def fields_changed(self, s: p.AlSession, state: dict[str, Any]) -> set[str]:
        """The daily sweep's REST side (decision 0490): the session's whole instrument list, and
        the bills whose own fields (title, dates, files, act) changed with no history row to say
        so. A bill with no stored digest yet, as every bill has on the first sweep after K-432,
        takes one silently."""
        held: dict[str, str] = state.setdefault("fields", {})
        out: set[str] = set()
        for number, row in self.session_list(s).items():
            digest = rest.fields_digest(row)
            if number in held and held[number] != digest:
                out.add(number)
            held[number] = digest
        self.ctx.counts["fields_changed"] += len(out)
        return out

    def history_pages(
        self, s: p.AlSession, since: str, first: list[dict[str, Any]], count: int
    ) -> list[dict[str, Any]]:
        """Every history row of the change list: the bills of the first page `alChanges` gave,
        then the rest from `alHistories` (K-268), as flat rows dated on or after `since`."""
        rows = self.pages(
            "alHistories",
            {"session": s.abbreviation, "since": since},
            f"{s.abbreviation}/changes/{since}",
            "changed",
            (first, count),
            "history",
        )
        return p.changed_histories(p.changed_bills(rows), s.abbreviation, since)

    def pages(
        self,
        operation: str,
        variables: dict[str, Any],
        key: str,
        field: str,
        first: tuple[list[dict[str, Any]], int] | None,
        name: str,
    ) -> list[dict[str, Any]]:
        """Every row of one list, `PAGE` at a time in id order (K-268, K-313). `first` is the
        first page another query already gave, with its count; with None, `operation` reads the
        first page too. Each page is stored raw before it is parsed (rule 3) and must hold every
        row from its offset up to `PAGE`. A row added or taken away mid-pass moves the count, and
        the offsets with it; then the pass starts again from the first row, up to `PAGE_TRIES`
        times. The rows gathered must be all `count` of them, or the run stops with
        `ShapeChanged`. A list that fits in one page takes one request."""
        rows: list[dict[str, Any]] = list(first[0]) if first else []
        count: int | None = first[1] if first else None
        sent = first is not None  # a request after the list's first one
        for _ in range(PAGE_TRIES):
            moved: int | None = None
            while count is None or len(rows) < count:
                offset = len(rows)
                got = self.query(
                    operation,
                    {**variables, "offset": offset, "limit": PAGE},
                    f"{key}/{offset}" if sent else key,
                )
                assert got is not None
                if sent:
                    self.ctx.counts[f"{name}_pages"] += 1
                sent = True
                page, now = p.parse_page(got[0], operation, field, offset, PAGE)
                if count is not None and now != count:
                    moved = now
                    break
                count = now
                rows += page
            if moved is None:
                assert count is not None
                p.whole(rows, count, f"{operation} {key}")
                return rows
            self.ctx.counts[f"{name}_passes_restarted"] += 1
            rows, count = [], moved
        raise p.ShapeChanged(f"{operation}: the {key} count kept moving over {PAGE_TRIES} passes")

    def agenda(
        self, meetings: Mapping[str, p.Meeting], changed: dict[str, set[str]]
    ) -> list[p.AgendaItem]:
        """The upcoming meetings' agenda items, from REST's `/agendas` (decision 0490). Bills
        newly on an upcoming agenda, on a meeting that moved, or on a meeting first seen are
        fetched again. The cursor keeps every item of the last answer, so an answer equal to it
        still serves a meeting first seen now."""
        ids = sorted(meetings, key=p.id_order)
        got = self.get(
            rest.AGENDAS_PATH, f"agenda/{self.today}", skip_sha=self.value.get("agenda_sha")
        )
        seen_digests: dict[str, str] = self.value.get("meeting_digests") or {}
        moved = {i for i in ids if seen_digests.get(i) not in (None, meetings[i].digest())}
        added = {i for i in ids if i not in seen_digests} if seen_digests else set()
        if got is None:
            self.ctx.counts["unchanged_agendas"] += 1
        else:
            self.value["agenda_sha"] = _sha(got.body)
            self.value["agenda_items"] = [asdict(a) for a in rest.parse_agendas(got.body)]
        items = [
            p.AgendaItem(**a)
            for a in self.value.get("agenda_items") or []
            if a["meeting_id"] in meetings
        ]
        if got is not None or moved or added:
            for item in items:
                if not item.bill or item.session not in changed:
                    continue
                state = self.value["state"][item.session]
                known = (state.get("agenda") or {}).get(item.bill) or []
                if item.meeting_id not in known or item.meeting_id in moved:
                    changed[item.session].add(item.bill)
        self.value["meeting_digests"] = {i: meetings[i].digest() for i in ids}
        return items

    def finish_live(self) -> None:
        for state in (self.value.get("state") or {}).values():
            pending = state.pop("pending_max_id", None)
            if pending is not None and not state.get("retry"):
                state["max_id"] = _max_id([state.get("max_id") or "0", pending])
            elif pending is not None:
                state["pending_max_id"] = pending

    def save(self) -> None:
        self.value["checked_at"] = self.now.isoformat()
        save_cursor(self.ctx.conn, SOURCE, AL, Cursor(self.value))


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _max_id(ids: Iterable[str]) -> str:
    return str(max((int(i) for i in ids), default=0))


def _meeting_value(m: p.Meeting) -> dict[str, Any]:
    out = asdict(m)
    out["starts_at"] = m.starts_at.isoformat()
    return out


def _meeting(value: Mapping[str, Any]) -> p.Meeting:
    """A meeting the cursor kept. One kept before the move has no `site_id` (decision 0459)."""
    return p.Meeting(**{**value, "starts_at": datetime.fromisoformat(value["starts_at"])})


# --- poll mode (K-762, decision 0726) -------------------------------------------------------------

# The run's own change list, trimmed to what the probe compares: the first page of changed bills
# with their history, and the new-bill count. It asks the same `since` and `afterId` the run does.
PROBE_QUERY = f"""
query ProbeChanges($session: String!, $since: DateTime!, $afterId: ID!, $limit: Int!) {{
  changed: instruments(
    where: [{{ sessionAbbreviation: {{ eq: $session }}, lastActionDate: {{ gte: $since }} }}]
    limit: $limit
    offset: 0
    order: ["id", "ASC"]
  ) {{ data {{ id instrumentNbr history {{ {q.HISTORY_BRIEF} }} }} count }}
  newBills: instruments(
    where: [{{ sessionAbbreviation: {{ eq: $session }}, id: {{ gt: $afterId }} }}]
    limit: $limit
    offset: 0
    order: ["id", "ASC"]
  ) {{ count }}
}}"""

# (the changed count, each changed bill's id and history digest, the new-bill count)
ProbeState = tuple[int, tuple[tuple[str, str], ...], int]


def probe_url(session: str, since: str, after_id: str) -> str:
    """The trimmed change list as a GET, with the same `X-Requested-With` header the site's own
    pages send, so the probe never posts a form."""
    variables = json.dumps(
        {"session": session, "since": since, "afterId": after_id, "limit": PAGE},
        separators=(",", ":"),
    )
    return f"{q.URL}?{urlencode({'query': PROBE_QUERY, 'variables': variables})}"


def _json_list(body: bytes, what: str) -> list[dict[str, Any]]:
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise fast.FetchFailed(f"{what}: not JSON ({e})") from e
    if not isinstance(doc, list):
        raise fast.FetchFailed(f"{what}: not a list")
    return [r for r in doc if isinstance(r, dict)]


def _changes_state(body: bytes, session: str) -> ProbeState:
    """What the probe compares: the changed count, each changed bill's id and a digest of its
    history rows, and the new-bill count. Neither the response's bytes nor the order of tied
    bills is compared: the site sends no ETag and may return tied rows in another order."""
    try:
        data = json.loads(body)["data"]
        changed = data["changed"]
        rows, count = changed["data"], changed["count"]
        new_count = data["newBills"]["count"]
    except (ValueError, KeyError, TypeError) as e:
        raise fast.FetchFailed(f"GraphQL changes: unexpected shape ({e})") from e
    if not isinstance(rows, list):
        raise fast.FetchFailed("GraphQL changes: changed rows are not a list")
    if not isinstance(count, int) or isinstance(count, bool):
        raise fast.FetchFailed("GraphQL changes: `changed` has no count")
    if not isinstance(new_count, int) or isinstance(new_count, bool):
        raise fast.FetchFailed("GraphQL changes: `newBills` has no count")
    try:
        checked = p.changed_bills(rows)
        prints = {
            str(r["id"]): p.history_digest(p.history_of({**r, "sessionAbbreviation": session}))
            for r in checked
        }
    except p.ShapeChanged as e:
        raise fast.FetchFailed(f"GraphQL changes: {e}") from e
    return count, tuple(sorted(prints.items(), key=lambda item: p.id_order(item[0]))), new_count


def _meetings_digest(body: bytes) -> tuple[tuple[Any, ...], ...]:
    rows = _json_list(body, f"GET /{rest.MEETINGS_PATH}")
    return tuple((r.get("id"), r.get("linxId"), r.get("startDate")) for r in rows)


def _agendas_digest(body: bytes) -> tuple[tuple[Any, ...], ...]:
    rows = _json_list(body, f"GET /{rest.AGENDAS_PATH}")
    return tuple(
        (r.get("id"), r.get("meetingId"), r.get("instrumentNbr"), r.get("hasPublicHearing"))
        for r in rows
    )


class ChangesProbe:
    """The cheap check of poll mode (K-762, decision 0726): the run's own change list, trimmed
    and sent as a GET, compared by its changed count, each changed bill's id and history digest,
    and its new-bill count (never by the response's bytes, because the site sends no ETag and its
    answer may carry a per-request field), plus conditional GETs of REST's meetings and agendas,
    compared by the ids and dates of their rows. The run tells the probe each session's `since`
    and `afterId` (`note`), so it asks exactly what the run reads; the first sight of each list is
    its baseline."""

    def __init__(self) -> None:
        self._windows: dict[str, tuple[str, str]] = {}
        self._states: dict[str, ProbeState] = {}
        self.rest = fast.SourceProbe()

    def note(self, windows: Mapping[str, tuple[str, str]]) -> None:
        self._windows = {s: (since, after_id) for s, (since, after_id) in windows.items()}

    def __call__(self, client: Any) -> bool:
        changed = False
        for session, (since, after_id) in sorted(self._windows.items()):
            resp = client.get(probe_url(session, since, after_id), headers=q.HEADERS)
            if resp.status != 200:
                raise fast.FetchFailed(f"{q.URL}: HTTP {resp.status}")
            current = _changes_state(resp.body, session)
            before = self._states.get(session)
            self._states[session] = current
            if before is not None and before != current:
                changed = True
        for path, digest in (
            (rest.MEETINGS_PATH, _meetings_digest),
            (rest.AGENDAS_PATH, _agendas_digest),
        ):
            if self.rest.check(client, rest.url(path), digest=digest):
                changed = True
        return changed


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    reload: str | None = None,
    note: Callable[[Mapping[str, tuple[str, str]]], None] | None = None,
) -> RunResult | None:
    """One run. With `reload` (an ALISON session abbreviation, `2026RS`), that session's bills
    are read again as a backfill (K-347), and the run starts whether or not it is due."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    ensure_state(conn, "al")
    conn.commit()
    value: dict[str, Any] = dict(load_cursor(conn, SOURCE, AL).value)
    if reload is not None:
        value.setdefault("reload", {}).setdefault(reload, {})
    session = fast.in_session(conn, AL, today)
    backfill_open = (
        bool(value.get("backfill")) or bool(value.get("reload")) or not value.get("state")
    )
    if reload is None and not fast.is_due(
        has_cursor=bool(value),
        backfill_open=backfill_open and bool(value),
        checked_at=value.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("al-alison"),
    ):
        return None
    kind: RunKind = "backfill" if backfill_open else "live"

    def work(ctx: RunContext) -> None:
        runner = Runner(ctx, value, now)
        runner.refresh_sessions()
        if note is not None:
            states = runner.value.get("state") or {}
            windows: dict[str, tuple[str, str]] = {}
            for abbr in runner.sessions:
                _, since, after_id = runner.window(states.get(abbr) or {})
                windows[abbr] = (since, after_id)
            note(windows)  # the probe asks the run's own since/afterId for each session
        if kind == "backfill" or runner.value.get("backfill"):
            runner.backfill()
            runner.reload()
            if kind == "backfill":
                runner.save()
                return
        runner.poll()
        runner.finish_live()
        runner.save()

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=AL,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


USAGE = (
    "usage: python -m {m} [--backfill <ALISON session>]\n"
    "       python -m {m} --recount <ALISON session> [--dry-run]"
)


def recount_main(argv: list[str]) -> int:
    """`--recount <session> [--dry-run]` (K-361): fill the stored roll calls that counted a
    member they did not list, from their stored responses (`recount`). No request to ALISON."""
    if len(argv) not in (1, 2) or not argv[0].strip() or argv[1:] not in ([], ["--dry-run"]):
        print(USAGE.format(m=MODULE), file=sys.stderr)
        return 2
    abbr, dry_run = argv[0].strip(), argv[1:] == ["--dry-run"]
    conn = connect(fast.normalizer_url())
    try:
        result = recount.run_recount(conn, fast.raw_store(), abbr, dry_run=dry_run)
    finally:
        conn.close()
    label = "dry run" if dry_run else f"run {result.run_id}"
    print(f"{label} {SOURCE} recount {abbr}: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--recount"]:
        return recount_main(argv[1:])
    reload: str | None = None
    if argv[:1] == ["--backfill"]:
        if len(argv) != 2 or not argv[1].strip():
            print(USAGE.format(m=MODULE), file=sys.stderr)
            return 2
        reload, argv = argv[1].strip(), []
    probe = ChangesProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module=MODULE,
        run=lambda conn, client, store: run_live(
            conn, client, store, reload=reload, note=probe.note
        ),
        probe=probe,
        jurisdiction_id=AL,
        timezone=TZ,
    )


MODULE = "kestrel_ingest.adapters.al_alison.live"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
