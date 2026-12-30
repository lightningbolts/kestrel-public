"""Extension hook registry for optional workspace integrations (K-1240, decision 1007).

Open-core ingest modules call the helper functions in this module instead of querying `app.*`
tables directly. When no workspace plugin is installed, `DefaultHooks` supplies safe no-op
defaults so `kestrel_ingest` runs and passes tests with only the `core`, `ingest`, `ml`, and
`os` schemas.

A private downstream (such as `kestrel-cloud`) provides workspace behavior either by:
1. Advertising a `kestrel_ingest.hooks` entry point (a callable returning an `IngestHooks`
   instance, or an `IngestHooks` instance itself), or
2. Shipping `kestrel_ingest.workspace_hooks` with a `build_hooks()` factory.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Protocol, cast

ENTRY_POINT_GROUP = "kestrel_ingest.hooks"
_EMPTY_DELIVERIES_CTE = (
    "select null::bigint as event_id, null::timestamptz as created_at,"
    " null::timestamptz as sent where false"
)


class IngestHooks(Protocol):
    """Optional workspace-backed hooks consumed by open-core ingest modules."""

    def version_has_drafts(self, cur: Any, version_id: Any) -> bool:
        """Whether any workspace amendment draft references this bill version or its sections."""
        ...

    def watched_bills(
        self, url: str, jurisdiction_id: str, session_identifier: str
    ) -> list[tuple[str, int]]:
        """(bill_type, base_number) pairs watched by active workspaces for one session."""
        ...

    def wa_deliveries_on(
        self,
        conn: Any,
        wa_id: str,
        start: datetime,
        end: datetime,
        delivery_columns: str,
        event_columns: str,
        event_joins: str,
    ) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
        """Raw (today_rows, related_rows) for Washington alert deliveries on a given day."""
        ...

    def benchmark_deliveries_cte(self) -> str:
        """SQL SELECT body for the `deliveries` CTE in `benchmark.collect`."""
        ...


class DefaultHooks:
    """Open-core no-op hooks used when no workspace plugin is installed."""

    def version_has_drafts(self, cur: Any, version_id: Any) -> bool:
        del cur, version_id
        return False

    def watched_bills(
        self, url: str, jurisdiction_id: str, session_identifier: str
    ) -> list[tuple[str, int]]:
        del url, jurisdiction_id, session_identifier
        return []

    def wa_deliveries_on(
        self,
        conn: Any,
        wa_id: str,
        start: datetime,
        end: datetime,
        delivery_columns: str,
        event_columns: str,
        event_joins: str,
    ) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
        del conn, wa_id, start, end, delivery_columns, event_columns, event_joins
        return [], []

    def benchmark_deliveries_cte(self) -> str:
        return _EMPTY_DELIVERIES_CTE


_active: IngestHooks | None = None


def _discover_hooks() -> IngestHooks:
    eps = importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)
    for ep in eps:
        loaded = ep.load()
        return cast(IngestHooks, loaded() if callable(loaded) else loaded)

    if importlib.util.find_spec("kestrel_ingest.workspace_hooks") is not None:
        mod = importlib.import_module("kestrel_ingest.workspace_hooks")
        factory = getattr(mod, "build_hooks", None)
        if callable(factory):
            return cast(IngestHooks, factory())

    return DefaultHooks()


def get_hooks() -> IngestHooks:
    """Return the active `IngestHooks` implementation, discovering it lazily once."""
    global _active
    if _active is None:
        _active = _discover_hooks()
    return _active


def set_hooks(hooks: IngestHooks | None) -> None:
    """Override the active hooks (or pass None to reset to lazy discovery)."""
    global _active
    _active = hooks


@contextmanager
def use_hooks(hooks: IngestHooks) -> Iterator[IngestHooks]:
    """Temporarily replace the active hooks (primarily for tests)."""
    previous = _active
    set_hooks(hooks)
    try:
        yield hooks
    finally:
        set_hooks(previous)


def version_has_drafts(cur: Any, version_id: Any) -> bool:
    return get_hooks().version_has_drafts(cur, version_id)


def watched_bills(url: str, jurisdiction_id: str, session_identifier: str) -> list[tuple[str, int]]:
    return get_hooks().watched_bills(url, jurisdiction_id, session_identifier)


def wa_deliveries_on(
    conn: Any,
    wa_id: str,
    start: datetime,
    end: datetime,
    delivery_columns: str,
    event_columns: str,
    event_joins: str,
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    return get_hooks().wa_deliveries_on(
        conn, wa_id, start, end, delivery_columns, event_columns, event_joins
    )


def benchmark_deliveries_cte() -> str:
    return get_hooks().benchmark_deliveries_cte()
