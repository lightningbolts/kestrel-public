"""The state rule sources and their run (K-973, decision 0870). None is scheduled: only the
Washington and federal rules are loaded in production (decision 0862)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.dates import legislative_date
from kestrel_ingest.rules import load, state, state_ia, state_il, state_la, state_va, store


@dataclass(frozen=True)
class Source:
    code: state.Code
    load: Callable[[state.Context], None]
    is_register: bool = False


SOURCES: dict[str, Source] = {
    s.code.adapter: s
    for s in (
        Source(state_va.CODE, state_va.load_code),
        Source(state_va.REGISTER, state_va.load_register, is_register=True),
        Source(state_ia.CODE, state_ia.load_code),
        Source(state_ia.REGISTER, state_ia.load_register, is_register=True),
        Source(state_il.CODE, state_il.load_code),
        Source(state_la.CODE, state_la.load_code),
        Source(state_la.REGISTER, state_la.load_register, is_register=True),
    )
}


def kind(conn: Any, adapter: str, backfill: bool, since: date | None = None) -> str:
    """'backfill' until one whole run has finished without an error, so a first load that was
    stopped stays silent when run again (rule 5)."""
    loaded, _ = store.last_complete_walk(conn, adapter)
    conn.commit()
    return "backfill" if backfill or since is not None or not loaded else "live"


def last_modified(run: Run, client: Any) -> Callable[[str], str | None]:
    """A file's Last-Modified or ETag from a HEAD, or None, which reads the file."""

    def head(url: str) -> str | None:
        try:
            resp = client.head(url)
        except Exception as err:
            run.error(url, f"{type(err).__name__}: {err}")
            return None
        return (resp.last_modified or resp.etag) if resp.status == 200 else None

    return head


def run_source(
    conn: Any,
    run: Run,
    get: load.Getter,
    head: Callable[[str], str | None],
    adapter: str,
    *,
    today: date | None = None,
    **options: Any,
) -> None:
    source = SOURCES[adapter]
    ctx = state.Context(
        conn=conn,
        run=run,
        get=get,
        head=head,
        as_of=today or legislative_date(datetime.now(UTC), source.code.zone),
        **options,
    )
    loaded, _ = store.last_complete_walk(conn, adapter)
    ctx.events = loaded and not run.is_backfill and not ctx.dry_run
    if source.is_register:
        # A register is read only once its state's code is stored: its cited sections name the
        # code, and a state with no stored code is not listed on the rules pages.
        if not state.code_is_stored(conn, source.code.code):
            conn.commit()
            run.counts["skipped_no_code"] = 1
            return
        conn.commit()
        source.load(ctx)
        return
    ctx.known = store.nodes(conn, source.code.code)
    conn.commit()
    source.load(ctx)
    state.finish_code(ctx, source.code)
