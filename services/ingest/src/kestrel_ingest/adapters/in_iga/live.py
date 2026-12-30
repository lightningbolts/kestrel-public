"""The Indiana fast adapter's live runner (K-127, decision 0163).

    python -m kestrel_ingest.adapters.in_iga.live

Cron starts it every 5 minutes under `flock -n` (infra/cron/crontab). With no key
(`INDIANA_API_KEY`, decision 0045) it prints that it skipped Indiana and writes nothing.

The IGA API has no confirmed list of what changed (decision 0163), so the runner re-reads
bills on a schedule instead:

* **Backfill.** With no cursor, the run lists every bill of the current session and writes each
  as a backfill: no events and no deliveries (rule 5). Progress is saved every few bills, so a
  stopped backfill resumes.
* **Live run**, at every start while a dated Indiana session covers today, else once a day:
  1. the session listing again every 30 minutes, so a newly filed bill is read at once;
  2. the bills on today's committee agendas and floor calendars, each at most every 15 minutes
     (the listings are read every 15 minutes; an endpoint that fails only costs these hints);
  3. then the bills read longest ago, enough of them that every bill is read within an hour in
     session (one twelfth of the session per 5-minute start), and every bill once a day out of
     session.

Every payload is stored raw before it is parsed (rule 3). A bill whose payloads (its JSON and
every actions page) are byte for byte the ones of its last committed read is not stored or
committed again: those bytes are stored already, and the committer would write nothing (rule
4; K-290, decision 0368). A bill that fails is retried at the next start. A rejected key (HTTP
401 or 403) or a robots.txt that disallows us fails the run.

Settings: INDIANA_API_KEY (else the Open States key file), KESTREL_NORMALIZER_DATABASE_URL,
R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL (rule 13).
"""

from __future__ import annotations

import hashlib
import math
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.in_iga import endpoints, hearings
from kestrel_ingest.adapters.in_iga.parse import (
    IN,
    SOURCE,
    TZ,
    action_page,
    actions_link,
    bills_named,
    listing_page,
    parse_bill,
    ref_key,
    session_year,
    split_name,
    todays_items,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, FetchFailed, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

RUN_EVERY = timedelta(minutes=5)  # the cron cadence
ROTATION = timedelta(hours=1)  # every bill is read within this, in session (the target)
LISTING_EVERY = timedelta(minutes=30)
HINT_EVERY = timedelta(minutes=15)
HINT_BILLS = 60  # agenda and calendar bills per start, at most
HINT_PAGES = 10  # pages of one meeting or calendar listing, at most
HINT_ITEMS = 30  # meetings and calendars of one day, at most
BACKFILL_CHUNK = 25


def ensure_in(conn: Any, session: str) -> None:
    """Indiana, its chambers and one session, as the Open States backfill writes them (on
    conflict, nothing): whichever source loads Indiana first creates the rows."""
    ensure_jurisdiction(conn, JURISDICTIONS["in"], {"lower": "House", "upper": "Senate"})
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'regular', true) on conflict do nothing",
        (IN, session, f"{session} Regular Session"),
    )
    conn.commit()


# --- the adapter ----------------------------------------------------------------------------------


class IndianaAdapter:
    """Fetches and parses one bill (`run_refs`); the schedule lives in the runner."""

    name = SOURCE
    jurisdictions = [IN]

    def __init__(self, client: Fetcher, today: date) -> None:
        self.client = client
        self.today = today
        self.raw_sink: Callable[[RawObject], None] | None = None
        self.skipped: list[str] = []
        self.prefetched: dict[str, RawObject] = {}  # read by the runner, handed to run_refs

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]:
        return iter(())

    def next_cursor(self) -> Cursor:
        return Cursor()

    @staticmethod
    def ref(key: str, link: str) -> RawRef:
        session, name = key.split("/")
        return RawRef(SOURCE, key, {"session": session, "name": name, "link": link})

    def fetch(self, ref: RawRef) -> RawObject:
        held = self.prefetched.pop(ref.key, None)
        if held is not None:
            return held
        return self.read(ref)

    def read(self, ref: RawRef) -> RawObject:
        bill = fast.get_part(self.client, "bill", endpoints.absolute(str(ref.params["link"])))
        parts: list[RawPart] = [bill]
        link = actions_link(bill.body)
        url = endpoints.absolute(link) if link else None
        seen: set[str] = set()
        while url and url not in seen and len(seen) < endpoints.MAX_PAGES:
            seen.add(url)
            name = "actions" if len(parts) == 1 else f"actions-{len(parts)}"
            page = fast.get_part(self.client, name, url)
            parts.append(page)
            _, nxt = action_page(page.body)
            url = endpoints.next_page(nxt) if nxt else None
        return RawObject(ref, tuple(parts))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        snap = parse_bill(
            raw.part("bill").body,
            [p.body for p in raw.parts if p.name.startswith("actions")],
            session=str(raw.ref.params["session"]),
            today=self.today,
        )
        if snap is None:
            self.skipped.append(raw.ref.key)  # an empty (vehicle) bill
            return []
        return [snap]


# --- state ----------------------------------------------------------------------------------------


@dataclass
class State:
    """The cursor in ingest.cursors ('in-iga', Indiana), as JSON:

    * `session`: the session year followed ('2027').
    * `links`: every bill of the session listing, by name ('HB1001'), with its API link.
    * `listed_at`: when the listing was last read.
    * `read_at`: when each bill was last read and committed.
    * `prints`: per bill, the digest of the payloads of its last committed read (K-290).
    * `hints`: today's agenda and calendar bills, and when they were listed.
    * `retry`: per bill key ('2027/HB1001'), failed runs and whether it failed in the backfill.
    * `backfill`: the bills of the first run and how many are done, until it finishes.
    * `checked_at`: the last finished run.
    """

    session: str = ""
    links: dict[str, str] = field(default_factory=dict)
    listed_at: str | None = None
    read_at: dict[str, str] = field(default_factory=dict)
    prints: dict[str, str] = field(default_factory=dict)
    hints: dict[str, Any] = field(default_factory=dict)
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    backfill: dict[str, Any] | None = None
    checked_at: str | None = None

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            session=str(value.get("session") or ""),
            links={str(k): str(v) for k, v in (value.get("links") or {}).items()},
            listed_at=value.get("listed_at"),
            read_at={str(k): str(v) for k, v in (value.get("read_at") or {}).items()},
            prints={str(k): str(v) for k, v in (value.get("prints") or {}).items()},
            hints=dict(value.get("hints") or {}),
            retry={str(k): dict(v) for k, v in (value.get("retry") or {}).items()},
            backfill=value.get("backfill"),
            checked_at=value.get("checked_at"),
        )

    def cursor(self) -> Cursor:
        value: dict[str, Any] = {
            "session": self.session,
            "links": self.links,
            "listed_at": self.listed_at,
            "read_at": self.read_at,
            "prints": self.prints,
            "hints": self.hints,
            "retry": self.retry,
            "checked_at": self.checked_at,
        }
        if self.backfill is not None:
            value["backfill"] = self.backfill
        return Cursor(value)


def _order(name: str) -> tuple[str, int]:
    return split_name(name)


def payload_print(raw: RawObject, session_ended: bool) -> str:
    """The digest of a bill's payloads, in order, and of the one input of `parse_bill` that is
    not in them (whether the session has ended, which turns with the year)."""
    h = hashlib.sha256(b"ended" if session_ended else b"open")
    for part in raw.parts:
        h.update(f"\0{part.name}\0{len(part.body)}\0".encode())
        h.update(part.body)
    return h.hexdigest()[:16]


def _older(stamp: str | None, now: datetime, age: timedelta) -> bool:
    return stamp is None or now - datetime.fromisoformat(stamp) >= age


@dataclass
class _Run(RunContext):
    state: State = field(default_factory=State)

    def commit(self, kind: RunKind, names: Iterable[str]) -> set[str]:
        """Fetch, store, parse, and commit these bills of the followed session. Returns the
        names that failed; the rest are marked read."""
        state = self.state
        ordered = sorted({n for n in names if n in state.links}, key=_order)
        if not ordered:
            return set()
        ensure_in(self.conn, state.session)
        adapter = IndianaAdapter(self.client, self.today)
        ended = self.today.year > int(state.session)
        stamp = self.now.isoformat()
        refs: list[RawRef] = []
        prints: dict[str, str] = {}
        for name in ordered:
            ref = adapter.ref(ref_key(state.session, name), state.links[name])
            try:
                raw = adapter.read(ref)
            except Exception:  # run_refs fetches it again and logs the failure its own way
                refs.append(ref)
                continue
            mark = payload_print(raw, ended)
            if state.prints.get(name) == mark:
                self.counts["same_payload"] += 1
                state.read_at[name] = stamp
                continue
            adapter.prefetched[ref.key] = raw
            prints[name] = mark
            refs.append(ref)
        if not refs:
            return set()
        result = run_refs(self.conn, adapter, self.store, self.run_id, kind, refs, timezone=TZ)
        self.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
        self.counts["vehicle_bills"] += len(adapter.skipped)
        self.errors.extend(result.errors)
        failed = {e["ref"].split("/", 1)[1] for e in result.errors}
        for ref in refs:
            name = str(ref.params["name"])
            if name in failed:
                state.prints.pop(name, None)  # read whole next time
                continue
            state.read_at[name] = stamp
            if name in prints:
                state.prints[name] = prints[name]
        return failed

    def save(self) -> None:
        save_cursor(self.conn, SOURCE, IN, self.state.cursor())

    def list_bills(self) -> set[str]:
        """Read the session listing into `links`. Returns the names that are new."""
        state = self.state
        found: dict[str, str] = {}
        url: str | None = endpoints.bills(state.session)
        seen: set[str] = set()
        while url and url not in seen and len(seen) < endpoints.MAX_PAGES:
            seen.add(url)
            part = fast.get_part(self.client, "listing", url)
            self.sink(
                RawObject(RawRef(SOURCE, f"{state.session}/listing/{len(seen)}", {}), (part,))
            )
            items, nxt = listing_page(part.body)
            found.update(items)
            url = endpoints.next_page(nxt) if nxt else None
        new = set(found) - set(state.links)
        state.links = found
        state.read_at = {k: v for k, v in state.read_at.items() if k in found}
        state.prints = {k: v for k, v in state.prints.items() if k in found}
        state.listed_at = self.now.isoformat()
        self.counts["listed"] = len(found)
        return new

    # --- backfill ----------------------------------------------------------------------------

    def backfill(self) -> None:
        state = self.state
        if state.backfill is None:
            state.session = session_year(self.today)
            self.list_bills()
            state.backfill = {"names": sorted(state.links, key=_order), "done": 0}
            self.save()
        todo = [str(k) for k in state.backfill["names"]]
        done = int(state.backfill["done"])
        self.counts["bills"] = len(todo) - done
        while done < len(todo):
            chunk = todo[done : done + BACKFILL_CHUNK]
            for name in self.commit("backfill", chunk):
                state.retry[ref_key(state.session, name)] = {"attempts": 1, "backfill": True}
            done += len(chunk)
            state.backfill["done"] = done
            self.save()
        state.backfill = None

    # --- hints -------------------------------------------------------------------------------

    def hinted(self) -> set[str]:
        """Today's agenda and calendar bills, listed at most every 15 minutes. A listing that
        fails costs only the hints: the rotation still reads every bill within the hour."""
        state = self.state
        today = self.today.isoformat()
        hints = state.hints
        if hints.get("date") == today and not _older(hints.get("at"), self.now, HINT_EVERY):
            return set(hints.get("names") or [])
        names: set[str] = set()
        for kind, url in (
            ("meetings", endpoints.meetings(state.session)),
            ("calendars", endpoints.calendars(state.session)),
        ):
            try:
                names |= self._hint_listing(kind, url)
            except (FetchFailed, ValueError):  # ShapeChanged is a ValueError
                self.counts[f"{kind}_unavailable"] += 1
        state.hints = {"date": today, "at": self.now.isoformat(), "names": sorted(names)}
        return names

    def _hint_listing(self, kind: str, url: str) -> set[str]:
        links: list[str] = []
        seen: set[str] = set()
        next_url: str | None = url
        while next_url and next_url not in seen and len(seen) < HINT_PAGES:
            seen.add(next_url)
            part = fast.get_part(self.client, kind, next_url)
            self.sink(
                RawObject(RawRef(SOURCE, f"{self.state.session}/{kind}/{len(seen)}", {}), (part,))
            )
            found, nxt = todays_items(part.body, self.today)
            links.extend(found)
            next_url = endpoints.next_page(nxt) if nxt else None
        names: set[str] = set()
        for link in list(dict.fromkeys(links))[:HINT_ITEMS]:
            part = fast.get_part(self.client, kind, endpoints.absolute(link))
            self.sink(RawObject(RawRef(SOURCE, f"{self.state.session}/{kind}{link}", {}), (part,)))
            names |= bills_named(part.body)
        self.counts[f"{kind}_today"] += len(links)
        return names

    # --- live --------------------------------------------------------------------------------

    def live(self) -> None:
        state = self.state
        current = session_year(self.today)
        wanted: list[str] = []
        if state.session != current:
            # A new session: its bills are news, so they are read live, not as a backfill.
            state.session = current
            state.links, state.read_at, state.hints, state.listed_at = {}, {}, {}, None
            state.prints = {}
            state.retry = {k: v for k, v in state.retry.items() if k.startswith(f"{current}/")}
        if _older(state.listed_at, self.now, LISTING_EVERY):
            new = self.list_bills()
            self.counts["bills_new"] = len(new)
            wanted.extend(sorted(new, key=_order))
        if self.session:
            hinted = [
                n
                for n in sorted(self.hinted(), key=_order)
                if n in state.links and _older(state.read_at.get(n), self.now, HINT_EVERY)
            ]
            self.counts["bills_hinted"] = len(hinted[:HINT_BILLS])
            wanted.extend(hinted[:HINT_BILLS])
        retry = {k.split("/", 1)[1] for k in state.retry}
        silent = {k.split("/", 1)[1] for k, v in state.retry.items() if v.get("backfill")}
        # This start's share of the rotation, longest unread first, whatever the hints took:
        # the time since the last start over the hour, so a start that flock skipped (a long
        # run before it) is made up. Out of session, every bill.
        share = len(state.links)
        if self.session:
            since = RUN_EVERY
            if state.checked_at:
                since = max(RUN_EVERY, self.now - datetime.fromisoformat(state.checked_at))
            share = min(len(state.links), math.ceil(len(state.links) * (since / ROTATION)))
        taken = set(wanted) | retry
        stale = sorted(
            (n for n in state.links if n not in taken),
            key=lambda n: (state.read_at.get(n, ""), _order(n)),
        )
        rotation = [n for n in stale[:share] if _older(state.read_at.get(n), self.now, RUN_EVERY)]
        self.counts["bills_rotation"] = len(rotation)
        live_names = set(wanted) | set(rotation) | (retry - silent)
        self.counts["bills"] = len(live_names | silent)
        failed = self.commit("live", live_names)
        failed |= self.commit("backfill", silent)
        for name in (live_names | silent) - failed:
            state.retry.pop(ref_key(state.session, name), None)
        for name in failed:
            key = ref_key(state.session, name)
            entry = state.retry.get(key, {})
            state.retry[key] = {**entry, "attempts": int(entry.get("attempts", 0)) + 1}


def in_session(conn: Any, today: date) -> bool:
    return fast.in_session(conn, IN, today)


def run_live(
    conn: Any, client: Fetcher, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    """One cron start. `client` is an `IgaHttp` (or a test's replay of one). Returns None when
    no run is due (out of session, checked today)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, IN).value
    state = State.load(cursor)
    session = in_session(conn, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=session,
        now=now,
        idle_every=idle_every("in-iga"),
    ):
        return None
    kind: RunKind = "backfill" if (not cursor or state.backfill is not None) else "live"

    def make_context(
        conn: Any,
        client: CountingClient,
        store: RawStore,
        run_id: int,
        kind: RunKind,
        now: datetime,
        today: date,
        session: bool,
    ) -> _Run:
        return _Run(conn, client, store, run_id, kind, now, today, session, state=state)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, _Run)
        if kind == "backfill":
            ctx.backfill()
        else:
            ctx.live()
        state.checked_at = now.isoformat()
        ctx.save()
        ctx.counts["retry"] = len(state.retry)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=IN,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
        make_context=make_context,
    )


# --- command line ---------------------------------------------------------------------------------


# K-762 (decision 0726): no poll probe. The IGA API is keyed and has no change list (decision
# 0163), so there is nothing cheap to probe. It keeps its 5-minute cron line.
def main(argv: list[str]) -> int:
    key = endpoints.api_key()
    if key is None:
        # Decision 0045: a state whose legislature-issued key is missing is skipped, not failed.
        print(f"{SOURCE}: skipped: no key ({endpoints.KEY_VAR})")
        return 0
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.in_iga.live",
        run=lambda conn, client, store: _with_hearings(conn, client, store, key),
    )


def _with_hearings(conn: Any, client: Any, store: RawStore, key: str) -> RunResult | None:
    """The bill run, then the meeting step, one shared keyed client (K-547, decision 0597)."""
    http = endpoints.IgaHttp(client.user_agent, key)
    result = run_live(conn, http, store)
    heard = hearings.run_hearings_live(conn, http, store)
    return result or heard


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
