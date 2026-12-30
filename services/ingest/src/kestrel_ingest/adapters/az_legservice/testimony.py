"""Arizona testimony from the Legislature's Request to Speak system (K-497, decision 0548).

    python -m kestrel_ingest.adapters.az_legservice.testimony
    python -m kestrel_ingest.adapters.az_legservice.testimony --backfill 57th-2nd-regular

The legservice call `RequestToSpeakBySessionIDBillNum` (SessionID, BillNum) answers one `RTS`
element per sign-in on the bill, in every committee that put it on an agenda: `CommitteeName`,
`AgendaDate`, `Representing` ('Self' or the organizations, comma-separated), `Opinion` (For,
Against, Neutral), `BeHeard`, `Testified` (1 when the person spoke), `PosDate`, and the person's
`First_Name`, `Last_name` and an optional `Comment`. The sign-ins are public, so decision 0522
covers storing the answer raw (rule 3). Names stop in this parser: the person's name is used only
to take it out of an organization string (`tx_witness.parse.clean_orgs`) and the comment is not
read. What is written holds organizations by name and individuals as counts (rule 11), through
`testimony.store`, as for Texas.

* **Hearings.** One per committee and agenda date, keyed `az-rts/<session>/<chamber>/<committee>/
  <date>` and shared by every bill heard there, held at midnight in Phoenix (the answer gives the
  date only). The answer names no chamber. A committee name only one chamber has gives its
  chamber; a name both have (Rules, Education, Government, Health and Human Services) takes the
  chamber of the one the bill's stored actions name, else the bill's own chamber.
* **Rows.** Opinion For is pro, Against con, Neutral other. A sign-in with `Testified` 1 is mode
  `testify`, any other `position_only` (asking to speak, `BeHeard`, is not speaking).
* **Which bills.** A session not yet read in full is read bill by bill as a backfill, the cursor
  saved as it goes. After that, each in-session start reads the bills with an action in the last
  `RECENT` days and then the longest unread, `PER_RUN` calls at most. An answer byte for byte the
  same as the last one is not written again (rule 4). `--backfill <session>` reads a past session
  in full, once.
* **Events.** A live run records `testimony.added` for organizations new to an item (K-1041,
  decision 0911). The first answer written for a bill is its history, whenever Kestrel came to
  hold the bill, so it records none, as a backfill records none (rule 5).

The `...FromDate` operations are not read: both answered HTTP 504 for a two-month window when
recorded (decision 0548), and the per-bill answer holds every sign-in.
"""

from __future__ import annotations

import hashlib
import html
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.az_legservice import endpoints
from kestrel_ingest.adapters.az_legservice.live import KNOWN_SESSION_IDS, Caller
from kestrel_ingest.adapters.az_legservice.parse import AZ, LOWER, TZ, UPPER, regular_session
from kestrel_ingest.adapters.tx_witness.parse import (
    Entry,
    Hearing,
    _split_orgs,
    clean_orgs,
    tally,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.orgs import OrgMatcher
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.committee_refs import CommitteeRow, load_committees
from kestrel_ingest.pipeline.committee_refs import resolve as resolve_committee
from kestrel_ingest.pipeline.legislators import committee_key
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor
from kestrel_ingest.testimony.store import ItemRecord, OrgRow, drop_items, write_item

SOURCE = "az-rts"
MODULE = "kestrel_ingest.adapters.az_legservice.testimony"
RECENT = timedelta(days=14)
PER_RUN = 300  # calls per in-session start, at most (about five minutes at one a second)
SAVE_EVERY = 25  # bills between cursor saves in a backfill
OPINION = {"for": "pro", "against": "con", "neutral": "other"}
_SELF_PIECE = re.compile(r"(?:^|,)\s*self\s*(?=,|$)", re.I)
# 'BUCKEYE, CITY OF', 'CHISPA ARIZONA, A PROGRAM OF LEAGUE OF CONSERVATION VOTERS, INC': the
# piece after the comma belongs to the one before.
_TAIL = re.compile(
    r"^(?:(?:city|town|county|village|state) of|an? (?:program|project|chapter|division) of\b)",
    re.I,
)


class ShapeChanged(ValueError):
    """The answer is not the recorded shape."""


@dataclass(frozen=True)
class SignIn:
    """One sign-in without the person."""

    committee: str
    day: date
    position: str
    mode: str
    orgs: tuple[str, ...]  # () for an individual


def _attrs(tag: str) -> dict[str, str]:
    return {k: html.unescape(v) for k, v in re.findall(r'([A-Za-z_]+)="([^"]*)"', tag)}


def organizations(representing: str, witness: tuple[str, str] | None) -> tuple[str, ...]:
    """The organizations a sign-in names, with any person's name taken out; () for 'Self'."""
    text = _SELF_PIECE.sub("", representing or "").strip(" ,")
    if not text:
        return ()
    pieces: list[str] = []
    for piece in _split_orgs(text):
        if pieces and _TAIL.match(piece):
            pieces[-1] = f"{pieces[-1]}, {piece}"
        else:
            pieces.append(piece)
    return clean_orgs(tuple(pieces), witness)


def parse_sign_ins(body: bytes) -> list[SignIn]:
    """Every sign-in of one `RequestToSpeakBySessionIDBillNum` answer. An answer with no
    sign-in is an empty list; one that is not the recorded shape raises ShapeChanged."""
    text = body.decode("utf-8", errors="replace")
    if "RequestToSpeakBySessionIDBillNumResult" not in text:
        raise ShapeChanged("not a RequestToSpeakBySessionIDBillNum answer")
    out = []
    for tag in re.findall(r"<RTS\b([^>]*)>", text):
        a = _attrs(tag)
        if "BillNum" not in a:
            continue  # the wrapper
        try:
            day = datetime.fromisoformat(a["AgendaDate"]).date()
            position = OPINION[a["Opinion"].strip().lower()]
            committee = " ".join(a["CommitteeName"].split())
        except (KeyError, ValueError) as e:
            raise ShapeChanged(f"a sign-in without {e}") from None
        witness = (a.get("First_Name", ""), a.get("Last_name", ""))
        out.append(
            SignIn(
                committee=committee,
                day=day,
                position=position,
                mode="testify" if a.get("Testified", "").strip() == "1" else "position_only",
                orgs=organizations(a.get("Representing", ""), witness),
            )
        )
    return out


def committee_chamber(
    name: str,
    committees: Sequence[CommitteeRow],
    bill_committees: set[str],
    bill_chamber: str | None,
) -> str | None:
    """The chamber of the committee a sign-in names (the answer gives none)."""
    found: dict[str, str] = {}
    for chamber in (LOWER, UPPER):
        own = [c for c in committees if c.chamber_id == chamber]
        cid = resolve_committee(name, own, chamber)
        if cid is not None:
            found[chamber] = cid
    if len(found) == 1:
        return next(iter(found))
    named = [ch for ch, cid in found.items() if cid in bill_committees]
    if len(named) == 1:
        return named[0]
    return bill_chamber


def hearing_key(session: str, chamber: str, committee: str, day: date) -> str:
    return f"{SOURCE}/{session}/{chamber}/{committee_key(committee).replace(' ', '-')}/{day}"


@dataclass(frozen=True)
class Bill:
    bill_id: str
    name: str  # 'HB2003'
    chamber: str | None
    committees: frozenset[str]  # committee ids its stored actions name


def session_bills(conn: Any, session: str) -> tuple[str | None, list[Bill], dict[str, date]]:
    """The session's id, its bills, and each bill's latest action date."""
    cur = conn.cursor()
    cur.execute(
        "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
        (AZ, session),
    )
    row = cur.fetchone()
    if row is None:
        conn.commit()
        return None, [], {}
    cur.execute(
        "select b.id::text, b.bill_type || b.base_number, b.origin_chamber_id,"
        " coalesce(array_agg(distinct a.committee_id::text)"
        "   filter (where a.committee_id is not null), '{}'),"
        " max(a.acted_on)"
        " from core.bills b left join core.bill_actions a"
        "   on a.bill_id = b.id and a.removed_at is null"
        " where b.session_id = %s and b.removed_at is null"
        " group by b.id order by b.bill_type, b.base_number",
        (row[0],),
    )
    bills, latest = [], {}
    for bill_id, name, chamber, committees, acted in cur.fetchall():
        bills.append(Bill(str(bill_id), str(name), chamber, frozenset(committees or ())))
        if acted is not None:
            latest[str(name)] = acted
    conn.commit()
    return str(row[0]), bills, latest


def session_id_for(session: str) -> int | None:
    return KNOWN_SESSION_IDS.get(session) or _AHEAD.get(session)


# SessionIDs past those Open States knows, from the Sessions answer recorded 2026-12-04.
_AHEAD = {"58th-1st-regular": 131}


class _Read:
    """One session's bills in one run."""

    def __init__(self, ctx: RunContext, session: str, st: dict[str, Any]) -> None:
        self.ctx, self.session, self.st = ctx, session, st
        self.prints: dict[str, str] = st.setdefault("prints", {})
        self.read_at: dict[str, str] = st.setdefault("read_at", {})
        self.matcher = OrgMatcher(SOURCE)
        self.committees: list[CommitteeRow] = []

    def bill(self, sid: int, session_id: str, b: Bill) -> bool:
        """Read and write one bill's sign-ins. False when it failed."""
        params = {"SessionID": sid, "BillNum": b.name}
        try:
            # The run's counting client: counted, and the connection given back while waiting.
            resp = self.ctx.client.call(endpoints.REQUEST_TO_SPEAK, params)
        except endpoints.CredentialsRejected:
            raise
        except Exception as e:  # noqa: BLE001 - the next start asks again
            self.ctx.errors.append({"ref": b.name, "error": f"{type(e).__name__}: {e}"})
            return False
        self.ctx.counts["calls"] += 1
        self.read_at[b.name] = self.ctx.now.isoformat()
        if resp.status != 200:
            self.ctx.errors.append({"ref": b.name, "error": f"HTTP {resp.status}"})
            return False
        mark = hashlib.sha256(resp.body).hexdigest()[:16]
        if self.prints.get(b.name) == mark:
            self.ctx.counts["same_answer"] += 1
            return True
        ref = RawRef(SOURCE, f"{self.session}/{b.name}", {})
        ids = self.ctx.sink(RawObject(ref, (fast.part_of("rts", resp),)))
        try:
            signs = parse_sign_ins(resp.body)
        except ShapeChanged as e:
            self.ctx.errors.append({"ref": b.name, "error": str(e)})
            return False
        conn = self.ctx.conn
        cur = conn.cursor()
        keys: set[str] = set()
        try:
            groups: dict[tuple[str, date], list[SignIn]] = {}
            for s in signs:
                groups.setdefault((s.committee, s.day), []).append(s)
            for (committee, day), group in sorted(groups.items()):
                chamber = committee_chamber(
                    committee, self.committees, set(b.committees), b.chamber
                )
                if chamber is None:
                    self.ctx.counts["no_chamber"] += 1
                    continue
                key = hearing_key(self.session, chamber, committee, day)
                keys.add(key)
                starts = datetime(day.year, day.month, day.day, tzinfo=ZoneInfo(TZ))
                t = tally(
                    Hearing(
                        chamber_id=chamber,
                        committee=committee,
                        starts_at=starts,
                        timed=False,
                        entries=tuple(Entry(s.position, s.mode, s.orgs) for s in group),  # type: ignore[arg-type]
                    )
                )
                record = ItemRecord(
                    hearing_key=key,
                    jurisdiction_id=AZ,
                    session_id=session_id,
                    chamber_id=chamber,
                    committee=committee,
                    starts_at=starts,
                    item_key=b.name,
                    bill_id=b.bill_id,
                    orgs=tuple(
                        OrgRow(o.name, o.normalized, o.position, o.mode, o.people) for o in t.orgs
                    ),
                    individuals=t.individuals,
                )
                self.ctx.counts.update(
                    write_item(
                        cur,
                        self.matcher,
                        record,
                        self.committees,
                        raw_object_id=ids.get("rts"),
                        run_id=self.ctx.run_id,
                        # The bill's first answer is its history (rule 5).
                        events_source=(
                            "az-rts" if self.ctx.kind == "live" and b.name in self.prints else None
                        ),
                    )
                )
            self.ctx.counts["items_removed"] += drop_items(
                cur,
                key_prefix=f"{SOURCE}/{self.session}/",
                item_key=b.name,
                keep=keys,
                now=self.ctx.now,
            )
            conn.commit()
        except Exception as e:
            conn.rollback()
            self.matcher.forget()
            self.ctx.errors.append({"ref": b.name, "error": f"{type(e).__name__}: {e}"})
            return False
        self.prints[b.name] = mark
        self.ctx.counts["bills_written"] += 1
        return True

    def run(self, state: dict[str, Any], *, live: bool) -> None:
        sid = session_id_for(self.session)
        session_id, bills, latest = session_bills(self.ctx.conn, self.session)
        if sid is None or session_id is None:
            self.ctx.errors.append({"ref": self.session, "error": "no such Arizona session"})
            return
        cur = self.ctx.conn.cursor()
        self.committees = load_committees(cur, AZ, session_id)
        self.ctx.conn.commit()
        if not self.st.get("done") or not live:
            todo = [b for b in bills if b.name not in self.prints]
        else:
            since = self.ctx.today - RECENT
            recent = [b for b in bills if latest.get(b.name, date.min) >= since]
            rest = sorted(
                (b for b in bills if b not in recent), key=lambda b: self.read_at.get(b.name, "")
            )
            todo = (recent + rest)[:PER_RUN]
        failed = 0
        for i, b in enumerate(todo, start=1):
            if not self.bill(sid, session_id, b):
                failed += 1
            if i % SAVE_EVERY == 0:
                save_cursor(self.ctx.conn, SOURCE, AZ, Cursor(state))
        if failed == 0 and all(b.name in self.prints for b in bills):
            self.st["done"] = True
        save_cursor(self.ctx.conn, SOURCE, AZ, Cursor(state))


def run(
    conn: Any,
    client: Caller,
    store: RawStore,
    *,
    now: datetime | None = None,
    backfill: str | None = None,
) -> RunResult | None:
    """One start. None when nothing is due (out of session, no backfill asked)."""
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    state: dict[str, Any] = dict(load_cursor(conn, SOURCE, AZ).value)
    held: dict[str, dict[str, Any]] = state.setdefault("sessions", {})
    session = fast.in_session(conn, AZ, today)
    if backfill is not None:
        sessions = [backfill]
    elif session:
        sessions = [regular_session(today)[0]]
    else:
        conn.commit()
        return None
    quiet = backfill is not None or any(not held.get(s, {}).get("done") for s in sessions)
    kind: RunKind = "backfill" if quiet else "live"

    def work(ctx: RunContext) -> None:
        for name in sessions:
            st = held.setdefault(name, {})
            _Read(ctx, name, st).run(state, live=backfill is None)
            st["checked_at"] = now.isoformat()
        save_cursor(ctx.conn, SOURCE, AZ, Cursor(state))

    return fast.run_cycle(
        conn,
        client,
        store,
        source=SOURCE,
        jurisdiction_id=AZ,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


# K-762 (decision 0726): no poll probe. The Request to Speak API has no sign-in change list
# (decision 0548). It keeps its hourly cron line.
def main(argv: list[str]) -> int:
    from kestrel_ingest.db import connect
    from kestrel_ingest.http import live_user_agent
    from kestrel_ingest.lease import LeasedConnection, OutOfTime

    backfill: str | None = None
    if argv[:1] == ["--backfill"] and len(argv) == 2:
        backfill = argv[1]
    elif argv:
        print(f"usage: python -m {MODULE} [--backfill <session>]", file=sys.stderr)
        return 2
    creds = endpoints.credentials()
    if creds is None:
        # Decision 0045: a source whose credentials are missing is skipped, not failed.
        print(f"{SOURCE}: skipped: no credentials ({endpoints.USER_VAR}, {endpoints.PASSWORD_VAR})")
        return 0
    conn = LeasedConnection(lambda: connect(fast.normalizer_url()))
    try:
        result = run(
            conn,
            endpoints.AzLegHttp(live_user_agent(), *creds),
            fast.raw_store(),
            backfill=backfill,
        )
    except OutOfTime as stop:
        result = stop.result
        print(f"{SOURCE}: backfill stopped for time; the next start resumes it")
    finally:
        conn.close()
    if result is None:
        print(f"{SOURCE}: nothing due")
        return 0
    print(f"run {result.run_id} {SOURCE}: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    import importlib

    sys.exit(importlib.import_module(MODULE).main(sys.argv[1:]))
