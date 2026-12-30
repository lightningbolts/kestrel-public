"""K-590: no order loader fetches inside a run item (decision 0619).

The live getter (backfill.loader.Loader.get) commits each raw payload before any parsing
(AGENTS.md rule 3). A commit inside `Run.item` ends the item's savepoint, so its
`release savepoint item` failed and the whole run with it. Louisiana, Michigan, Nevada, and New
Mexico read each new order's own document for its date, and all four failed every run in
production. The recorded-file getters in the K-566 and K-570 tests never commit, so they missed
it. These tests replay the same files through a getter that fails when it is called inside an
item.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import test_k566_orders as k566
import test_k570_orders as k570
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.orders import sources
from kestrel_ingest.orders.__main__ import MI, load_mi

conn = k570.conn  # the rolled-back kestrel_normalizer connection fixture


class GuardedRun(Run):
    """A run that knows whether one of its items is open."""

    in_item = False

    @contextmanager
    def item(self, where: str) -> Iterator[None]:
        self.in_item = True
        try:
            with super().item(where):
                yield
        finally:
            self.in_item = False


def guarded(replay: Any) -> Any:
    def get(url: str) -> Any:
        assert not replay.run.in_item, f"fetched {url} inside an item; the live getter commits"
        return replay(url)

    return get


def test_detail_states_fetch_each_document_before_its_item(conn: Any, tmp_path: Path) -> None:
    k570.clear(conn)
    for code, (jurisdiction_id, adapter, load, _url) in k570.DETAIL_STATES.items():
        replay = k570.Replay(conn, tmp_path, adapter)
        run = replay.run = GuardedRun(conn, adapter, "live", jurisdiction_id, commit_every=None)
        load(conn, run, guarded(replay), text_limit=0, **k570.DETAIL_KWARGS[code])
        run.finish()
        assert run.errors == [], code
        assert run.counts["added"] == 1 and run.counts["text_changed"] == 1, code


def test_michigan_fetches_each_pdf_before_its_item(conn: Any, tmp_path: Path) -> None:
    k566.clear(conn)
    replay = k566.Replay(conn, tmp_path, sources.MI_ADAPTER)
    run = replay.run = GuardedRun(conn, sources.MI_ADAPTER, "live", MI, commit_every=None)
    load_mi(
        conn,
        run,
        guarded(replay),
        text_limit=0,
        max_pages=1,
        first_url=k566.MANIFEST["mi/list-2025.html"],
        limit=3,
    )
    run.finish()
    assert run.errors == []
    assert run.counts["added"] == 2 and run.counts["listed"] == 3
    assert run.counts["skipped_no_date"] == 1
