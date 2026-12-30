"""The Kentucky fast adapter's live runner (K-125, decision 0238).

    python -m kestrel_ingest.adapters.ky_lrc.live

Cron starts it every 15 minutes under `flock -n` (infra/cron/crontab). The session is the
Kentucky `core.sessions` row that covers today, else the latest one; its identifier gives the
Record's code ('2026RS' is `record/26rs/`). The Record has no session index (`/record/` answers
403), so the next regular session is found on the Record itself (K-250, decision 0325): each
start asks for the next year's bill lists (`record/27rs/house_bills.html`) at most once an hour,
and once one lists a bill the session gets its `core.sessions` row and is followed from that
start, before it convenes and before Open States adds it. Each start does one of:

* **Backfill.** With no cursor, or a cursor for an earlier session, the run reads the four bill
  and resolution lists and writes every measure as a backfill run: no events and no deliveries
  (AGENTS.md rule 5). Progress is saved every few bills, so a stopped backfill resumes.
* **Live run** (`ingest.runs.kind` 'live'), on every start while a dated Kentucky session covers
  today, else once a day. It reads both chambers' proceedings pages (two requests). When a page's
  bytes are new it is stored raw (rule 3) and parsed; when what it says or the Record's compile
  stamp changed, every bill it names is read again: the bill page, then its `vote_history.pdf`
  by a conditional GET (an unchanged PDF answers 304 and its stored copy is parsed again). Bills
  that failed are retried on the next start. A bill the runner has never written (it was
  introduced after the backfill) is written live, so its introduction alerts; a bill that failed
in the backfill is written silently when its retry succeeds.

Every bill goes through the shared committer (`pipeline.runner.run_refs`): the content hash
writes nothing for an unchanged bill (rule 4), and the action hash (rule 8) makes an action the
Open States run already wrote the same row.

The proceedings pages answer with no ETag or Last-Modified, so a poll costs two full pages
(about 75 KB). The proceedings page is replaced by the next legislative day's compile: a day
the runner misses is caught by the bill pages, which keep every action, only when the next
day names the bill again, so the in-session poll must run at least once between compiles.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), KESTREL_BOT_DOMAIN and
SCRAPER_CONTACT_EMAIL (the run refuses to start without both, rule 13).
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.ky_lrc import hearings
from kestrel_ingest.adapters.ky_lrc.parse import (
    KY,
    LIST_PAGES,
    PROCEEDINGS_PAGES,
    SOURCE,
    TZ,
    bill_page,
    listed_bills,
    page_url,
    parse_bill_page,
    parse_proceedings,
    parse_vote_history,
    regular_session,
    session_code,
    snapshot,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.fast.sessions import due_probe, ensure_session
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.snapshot import BillSnapshot

BACKFILL_CHUNK = 25  # bills between saved backfill progress
MAX_ATTEMPTS = 5  # a bill that fails this many runs in a row is dropped from the retry list


@dataclass(frozen=True)
class Session:
    identifier: str  # core.sessions.identifier: '2026RS'
    end_date: date | None

    @property
    def code(self) -> str:
        return session_code(self.identifier)


def current_session(conn: Any, today: date, posted: Sequence[str] = ()) -> Session | None:
    """The dated Kentucky session that covers today, else the one that started last. A session
    the Record has `posted` (its bill lists list bills) counts before it convenes."""
    cur = conn.cursor()
    cur.execute(
        "select identifier, end_date from core.sessions"
        " where jurisdiction_id = %s and start_date is not null"
        " and (start_date <= %s or identifier = any(%s))"
        " and identifier ~ '^[0-9]{4}[A-Z]+[0-9]*$'"
        " order by (end_date is null or end_date >= %s) desc, start_date desc, identifier desc"
        " limit 1",
        (KY, today, list(posted), today),
    )
    row = cur.fetchone()
    conn.commit()
    return None if row is None else Session(str(row[0]), row[1])


class RecordAdapter:
    """One session's bill pages through the shared runner (`run_refs`). A ref is a bill page;
    `fetch` reads the page and its vote history, and `parse` builds the snapshot."""

    name = SOURCE
    jurisdictions = [KY]

    def __init__(
        self,
        client: Any,
        store: RawStore,
        session: Session,
        today: date,
        validators: dict[str, dict[str, str]],
    ) -> None:
        self.client = client
        self.store = store
        self.session = session
        self.today = today
        self.validators = validators
        self.raw_sink: Any = None
        self.skipped: list[str] = []
        self._pdf: dict[str, bytes] = {}  # vote history bodies, by bill page, for parse

    def ref(self, page: str) -> RawRef:
        return RawRef(SOURCE, f"{self.session.code}/{page}", {"page": page})

    def changed_since(self, cursor: Cursor) -> list[RawRef]:  # the runner picks the refs
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def fetch(self, ref: RawRef) -> RawObject:
        page = str(ref.params["page"])
        part = fast.get_part(self.client, "legislation", page_url(self.session.code, page))
        parts = [part]
        self._pdf.pop(page, None)
        votes = parse_bill_page(part.body, self.session.code, page).votes_url
        if votes:
            body, fresh = self._vote_history(votes)
            if fresh is not None:
                parts.append(fresh)
            if body is not None:
                self._pdf[page] = body
        return RawObject(ref, tuple(parts))

    def _vote_history(self, url: str) -> tuple[bytes | None, RawPart | None]:
        """The PDF's body, and a part to store when it is new. A 304 reads the stored copy; if
        that is gone, the PDF is fetched in full."""
        held = self.validators.get(url, {})
        if held.get("sha"):
            resp = self.client.get(
                url, etag=held.get("etag"), last_modified=held.get("last_modified")
            )
            if resp.status == 304:
                try:
                    return self.store.get(object_key(SOURCE, bytes.fromhex(held["sha"]))), None
                except Exception:  # noqa: BLE001 - the copy is missing: read it again in full
                    resp = self.client.get(url)
        else:
            resp = self.client.get(url)
        if resp.status == 404:  # linked before it is posted
            self.validators.pop(url, None)
            return None, None
        if resp.status != 200:
            raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
        part = fast.part_of("votes", resp)
        entry = {"sha": part.sha256.hex()}
        entry.update(
            {k: v for k, v in (("etag", resp.etag), ("last_modified", resp.last_modified)) if v}
        )
        self.validators[url] = entry
        return resp.body, part

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        page = str(raw.ref.params["page"])
        parsed = parse_bill_page(raw.part("legislation").body, self.session.code, page)
        pdf = self._pdf.get(page)
        votes = parse_vote_history(pdf, self.session.code) if pdf else ()
        ended = self.session.end_date is not None and self.today > self.session.end_date
        return [
            snapshot(
                parsed,
                session_identifier=self.session.identifier,
                code=self.session.code,
                votes=votes,
                session_ended=ended,
            )
        ]


@dataclass
class State:
    """The cursor, as `ingest.cursors` holds it."""

    session: str | None = None
    backfill: dict[str, Any] | None = None  # {'pages': [...], 'done': n} while one runs
    proceedings: dict[str, dict[str, str]] = field(
        default_factory=dict
    )  # page -> sha, digest, updated
    validators: dict[str, dict[str, str]] = field(default_factory=dict)
    # bill page -> {'attempts': n, 'backfill': True when it failed in the backfill, so it is
    # written silently when it finally commits}
    retry: dict[str, dict[str, Any]] = field(default_factory=dict)
    checked_at: str | None = None
    posted: list[str] = field(default_factory=list)  # sessions found on the Record ahead
    probed: dict[str, str] = field(default_factory=dict)  # session -> last empty probe

    @classmethod
    def load(cls, value: dict[str, Any]) -> State:
        return cls(
            session=value.get("session"),
            backfill=value.get("backfill"),
            proceedings={k: dict(v) for k, v in (value.get("proceedings") or {}).items()},
            validators={k: dict(v) for k, v in (value.get("validators") or {}).items()},
            retry={k: dict(v) for k, v in (value.get("retry") or {}).items()},
            checked_at=value.get("checked_at"),
            posted=list(value.get("posted") or []),
            probed=dict(value.get("probed") or {}),
        )

    def cursor(self) -> Cursor:
        return Cursor(
            {
                "session": self.session,
                "backfill": self.backfill,
                "proceedings": self.proceedings,
                "validators": self.validators,
                "retry": self.retry,
                "checked_at": self.checked_at,
                "posted": self.posted,
                "probed": self.probed,
            }
        )


def _commit(
    ctx: RunContext,
    adapter: RecordAdapter,
    kind: RunKind,
    pages: list[str],
    silent: set[str] | None = None,
) -> set[str]:
    """Fetch, store, parse, and commit these bill pages. Returns the pages that failed. A page
    in `silent` is written as a backfill even in a live run."""
    if not pages:
        return set()
    refs = [adapter.ref(p) for p in pages]

    def kind_of(snap: BillSnapshot) -> RunKind:
        page = f"{snap.bill_type.lower()}{snap.base_number}.html"
        return "backfill" if silent is not None and page in silent else kind

    result = run_refs(
        ctx.conn, adapter, ctx.store, ctx.run_id, kind, refs, timezone=TZ, kind_of=kind_of
    )
    ctx.counts.update({k: v for k, v in result.counts.items() if k != "skipped"})
    ctx.errors.extend(result.errors)
    return {e["ref"].split("/", 1)[1] for e in result.errors}


def _backfill(ctx: RunContext, state: State, session: Session, adapter: RecordAdapter) -> None:
    if state.backfill is None:
        pages: set[str] = set()
        for name in LIST_PAGES:
            part = fast.get_part(ctx.client, name, page_url(session.code, name))
            ctx.sink(RawObject(RawRef(SOURCE, f"{session.code}/{name}"), (part,)))
            pages |= set(listed_bills(part.body))
        state.backfill = {"pages": sorted(pages, key=_order), "done": 0}
        save_cursor(ctx.conn, SOURCE, KY, state.cursor())
    todo = [str(p) for p in state.backfill["pages"]]
    done = int(state.backfill["done"])
    ctx.counts["bills"] += len(todo) - done
    while done < len(todo):
        chunk = todo[done : done + BACKFILL_CHUNK]
        for page in _commit(ctx, adapter, "backfill", chunk):
            state.retry[page] = {"attempts": 1, "backfill": True}
        done += len(chunk)
        state.backfill["done"] = done
        save_cursor(ctx.conn, SOURCE, KY, state.cursor())
    state.backfill = None


def next_regular_year(conn: Any, today: date) -> int:
    """The year after the newest Kentucky regular session in core.sessions."""
    cur = conn.cursor()
    cur.execute(
        "select max(left(identifier, 4)::int) from core.sessions where jurisdiction_id = %s"
        " and identifier ~ '^[0-9]{4}RS$'",
        (KY,),
    )
    newest = cur.fetchone()[0]
    conn.commit()
    return today.year if newest is None else int(newest) + 1


def discover(ctx: RunContext, state: State, today: date) -> Session | None:
    """The next regular session, once its House or Senate bill list on the Record lists a bill:
    its row is made and it is returned. A list that is not posted (404) or lists nothing is
    asked about again no sooner than an hour later."""
    identifier, name, start, end = regular_session(next_regular_year(ctx.conn, today))
    code = session_code(identifier)
    if identifier in state.posted or not due_probe(state.probed, identifier, ctx.now):
        return None
    for list_page in ("house_bills.html", "senate_bills.html"):
        resp = ctx.client.get(page_url(code, list_page))
        if resp.status != 200:
            continue
        part = fast.part_of(list_page, resp)
        ctx.sink(RawObject(RawRef(SOURCE, f"{code}/{list_page}"), (part,)))
        if listed_bills(part.body):
            break
    else:
        state.probed[identifier] = ctx.now.isoformat()
        ctx.counts["sessions_not_posted"] += 1
        return None
    state.probed.pop(identifier, None)
    ensure_state(ctx.conn, "ky")
    if ensure_session(ctx.conn, KY, identifier, name, "regular", start, end):
        ctx.counts["sessions_created"] += 1
    state.posted = sorted({*state.posted, identifier})
    return Session(identifier, end)


def _order(page: str) -> tuple[str, int]:
    b = bill_page(page)
    return ("", 0) if b is None else (b.prefix, b.number)


def _proceedings(ctx: RunContext, state: State, session: Session) -> set[str]:
    """Both chambers' proceedings pages. Returns the bill pages to read: every bill a page names
    when what it says, or the Record's compile stamp, changed since the last read."""
    wanted: set[str] = set()
    for name in PROCEEDINGS_PAGES:
        part = fast.get_part(ctx.client, name, page_url(session.code, name))
        held = state.proceedings.get(name, {})
        sha = part.sha256.hex()
        if sha == held.get("sha"):
            ctx.counts["proceedings_unchanged"] += 1
            continue
        ctx.sink(RawObject(RawRef(SOURCE, f"{session.code}/{name}"), (part,)))
        day = parse_proceedings(part.body)
        if day.digest != held.get("digest") or day.updated != held.get("updated"):
            wanted |= set(day.pages)
            ctx.counts["proceedings_changed"] += 1
        state.proceedings[name] = {"sha": sha, "digest": day.digest, "updated": day.updated or ""}
    return wanted


def _restart(state: State, session: Session) -> State:
    """A cursor for a session the runner has not read: a new silent load, keeping the
    conditional GET validators and what discovery knows."""
    return State(
        session=session.identifier,
        validators=state.validators,
        posted=[p for p in state.posted if p >= session.identifier],
        probed=state.probed,
    )


def run_live(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    now: datetime | None = None,
    note: Callable[[str], None] | None = None,
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    state = State.load(load_cursor(conn, SOURCE, KY).value)
    found_session = current_session(conn, today, state.posted)
    if found_session is None:
        raise RuntimeError("no dated Kentucky session in core.sessions: run Open States first")
    session: Session = found_session
    if note is not None:
        note(session.code)  # the poll probe reads the same two proceedings pages
    if state.session != session.identifier:  # a new session: a new silent load
        state = _restart(state, session)
    in_session = fast.in_session(conn, KY, today) or fast.prefiling(conn, KY, today)
    loaded = state.backfill is None and bool(state.proceedings)
    due = fast.is_due(
        has_cursor=loaded,
        backfill_open=state.backfill is not None,
        checked_at=state.checked_at,
        session=in_session,
        now=now,
        idle_every=idle_every("ky-lrc"),
    )
    if not due:
        return None
    kind: RunKind = "live" if loaded else "backfill"

    def work(ctx: RunContext) -> None:
        nonlocal session, state
        # The next session is looked for once this one has adjourned (no prefiling while the
        # General Assembly sits).
        ended = session.end_date is not None and session.end_date < today
        found = discover(ctx, state, today) if ended else None
        if found is not None:  # read from this start, silently (rule 5)
            session, state = found, _restart(state, found)
        adapter = RecordAdapter(ctx.client, ctx.store, session, today, state.validators)
        if kind == "backfill" or found is not None:
            _backfill(ctx, state, session, adapter)
            # The day's proceedings as the starting point: the next change is what alerts.
            _proceedings(ctx, state, session)
        else:
            wanted = _proceedings(ctx, state, session) | set(state.retry)
            ctx.counts["bills"] += len(wanted)
            pages = sorted(wanted, key=_order)
            silent = {p for p, entry in state.retry.items() if entry.get("backfill")}
            failed = _commit(ctx, adapter, "live", pages, silent)
            for page in pages:
                if page not in failed:
                    state.retry.pop(page, None)
                    continue
                entry = state.retry.setdefault(page, {"attempts": 0})
                entry["attempts"] = int(entry.get("attempts", 0)) + 1
                if entry["attempts"] >= MAX_ATTEMPTS:
                    state.retry.pop(page)
                    ctx.counts["dropped"] += 1
        state.checked_at = now.isoformat()
        save_cursor(ctx.conn, SOURCE, KY, state.cursor())

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=KY,
        kind=kind,
        now=now,
        today=today,
        session=in_session,
        work=work,
    )


def _with_hearings(conn: Any, client: Any, store: Any, result: Any) -> Any:
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


class ProceedingsProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of the two
    proceedings pages the run reads first, with their validators and last SHA-256 kept in
    memory. The Record sends no ETag or Last-Modified, so a quiet poll costs the same two pages
    (about 75 KB each) the run reads; a changed page is a change. The session code comes from the
    run, which resolves it from `core.sessions` before the first probe (decision 0678)."""

    def __init__(self) -> None:
        self.state = fast.SourceProbe()
        self.code: str | None = None

    def note(self, code: str) -> None:
        self.code = code

    def __call__(self, client: Any) -> bool:
        if self.code is None:
            return False
        return self.state.changed(client, [page_url(self.code, name) for name in PROCEEDINGS_PAGES])


def main(argv: list[str]) -> int:
    probe = ProceedingsProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.ky_lrc.live",
        run=lambda conn, client, store: _with_hearings(
            conn, client, store, run_live(conn, client, store, note=probe.note)
        ),
        probe=probe,
        jurisdiction_id=KY,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
