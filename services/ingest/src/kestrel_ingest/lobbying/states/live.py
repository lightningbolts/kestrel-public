"""Load one state's lobbying data (K-959, decision 0861).

python -m kestrel_ingest.lobbying.states.live STATE [--allow-loss] [--scheduled]

STATE is one of ca, co, il, tx, oh, md, nv, ia, nc, ne, sd, tn, ny, or, la, id, al, ct, ky.

State loads run one after another, a scheduled one and one started by hand alike: a load waits for
the one before it on a database lock, so it does not matter which host or command started it. The
crontab lines also share one file lock, so there a load waits without holding a worker slot.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Iterable, Mapping
from typing import Any

from kestrel_ingest.lobbying.states import base
from kestrel_ingest.lobbying.states.alabama import Alabama
from kestrel_ingest.lobbying.states.california import California
from kestrel_ingest.lobbying.states.colorado import Colorado
from kestrel_ingest.lobbying.states.connecticut import Connecticut
from kestrel_ingest.lobbying.states.idaho import Idaho
from kestrel_ingest.lobbying.states.illinois import Illinois
from kestrel_ingest.lobbying.states.iowa import Iowa
from kestrel_ingest.lobbying.states.kentucky import Kentucky
from kestrel_ingest.lobbying.states.louisiana import Louisiana
from kestrel_ingest.lobbying.states.maryland import Maryland
from kestrel_ingest.lobbying.states.nebraska import Nebraska
from kestrel_ingest.lobbying.states.nevada import Nevada
from kestrel_ingest.lobbying.states.new_york import NewYork
from kestrel_ingest.lobbying.states.north_carolina import NorthCarolina
from kestrel_ingest.lobbying.states.ohio import Ohio
from kestrel_ingest.lobbying.states.oregon import Oregon
from kestrel_ingest.lobbying.states.south_dakota import SouthDakota
from kestrel_ingest.lobbying.states.tennessee import Tennessee
from kestrel_ingest.lobbying.states.texas import Texas

STATES: dict[str, type[base.State]] = {
    "ca": California, "co": Colorado, "il": Illinois, "tx": Texas,
    "oh": Ohio,
    "md": Maryland,
    "nv": Nevada,
    "ia": Iowa,
    "nc": NorthCarolina,
    "ne": Nebraska,
    "sd": SouthDakota,
    "tn": Tennessee,
    "ny": NewYork,
    "or": Oregon,
    "la": Louisiana,
    "id": Idaho,
    "al": Alabama,
    "ky": Kentucky,
    "ct": Connecticut,
}  # fmt: skip
LOCK = 959_861  # session advisory lock key: one state load at a time
WAIT = 3600  # seconds to wait for the load before this one, for a load started by hand
NOT_NOW = 75  # the exit status of a load that did not get its turn (as infra/worker/slot.sh)


def patience(env: Mapping[str, str] = os.environ) -> float:
    """How long to wait for a turn. A crontab line states KC_WAIT, and waits that long here too, so
    a long load started by hand (Iowa's whole list, decision 0903) delays it and never costs it."""
    return float(env.get("KC_WAIT") or WAIT)


def wait_turn(conn: Any, wait: float = WAIT, pause: float = 15) -> bool:
    """Take the lock on `conn`, a session connection, which holds it until it closes."""
    until = time.monotonic() + wait
    while True:
        cur = conn.cursor()
        cur.execute("select pg_try_advisory_lock(%s)", (LOCK,))
        mine = bool(cur.fetchone()[0])
        conn.commit()
        if mine or time.monotonic() >= until:
            return mine
        time.sleep(pause)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.lobbying.states.live")
    parser.add_argument("state", choices=sorted(STATES))
    parser.add_argument(
        "--allow-loss",
        action="store_true",
        help="remove at once every stored row the source lacks, also when a year lost more than a"
        " third of its rows (check the source first)",
    )
    parser.add_argument(
        "--scheduled",
        action="store_true",
        help="the crontab's run: record alerts for new filings (decision 0956). Never by hand",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.rawstore import default_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    state = STATES[args.state]()
    if args.allow_loss and hasattr(state, "allow_loss"):
        state.allow_loss = True  # these also refuse a list that lost rows (decision 0887)
    turn = connect(session=True)
    if not wait_turn(turn, patience()):
        turn.close()
        print(f"{state.source}: another state load is still running; try again later")
        return NOT_NOW
    conn = connect()
    try:
        client = PoliteClient(live_user_agent(), timeout=180)
        # These end their run at a 429 that states no wait (decision 0889).
        client.asks_after_429 = not getattr(state, "ends_when_refused", False)
        run = base.run_state(
            conn, client, default_store(), state, allow_loss=args.allow_loss,
            scheduled=args.scheduled,
        )  # fmt: skip
        counts = dict(run.counts)
        print(f"run {run.id} {state.source} ({run.kind}): {counts} errors={len(run.errors)}")
        for e in run.errors[:20]:
            print(f"  {e['where']}: {e['message']}", file=sys.stderr)
        # The pages read rollups, not these rows (K-939, decision 0840).
        # After a run that read nothing there is nothing to roll up, nor a check to report.
        # A failed run that wrote rows still owes their rollup.
        base.refresh_rollups(conn, state, checked=run.status != "failed")
        return 1 if run.errors else 0
    finally:
        conn.close()
        turn.close()


if __name__ == "__main__":
    sys.exit(main())
