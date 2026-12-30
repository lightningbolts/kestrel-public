"""Iowa's list pages fail now and then and answer a moment later (K-1062, decision 0903)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying.states import base, iowa
from test_k1006_state_lobbying import PAGE2, TODAY, Site, conn, load, store, stored

__all__ = ["conn", "store"]  # fixtures


class Failing(Site):
    """The recorded list, with these answers for its second page before the real one."""

    def __init__(self, answers: Iterator[int]) -> None:
        super().__init__("ia")
        self.answers = answers

    def get(self, url: str, **kwargs: Any) -> Response:
        got = super().get(url, **kwargs)
        if got.url.endswith(PAGE2) and (status := next(self.answers, 200)) != 200:
            return Response(got.url, status, "text/html", b"<html>Server Error</html>")
        return got


def read(conn: Any, store: DirStore, site: Site, today: date = TODAY) -> tuple[Any, list[float]]:
    waited: list[float] = []

    def sleep(seconds: float) -> None:
        assert conn._transaction_status == b"I", "a wait inside an open transaction"
        waited.append(seconds)

    return base.run_state(conn, site, store, iowa.Iowa(_sleep=sleep), today), waited


def test_a_page_that_fails_is_asked_again(conn: Any, store: DirStore) -> None:
    got, waited = read(conn, store, Failing(iter([500, 503])))
    assert not got.errors and waited == [10.0, 60.0]
    assert got.counts["pages_asked_again"] == 2
    rows = stored(conn, "ia")
    assert len(rows) == got.counts["reports_added"] > 30


def test_a_page_that_keeps_failing_loads_nothing(conn: Any, store: DirStore) -> None:
    site = Failing(iter([500] * 99))
    got, waited = read(conn, store, site)
    assert waited == list(iowa.WAITS)
    assert sum(url.endswith(PAGE2) for url in site.asked) == len(iowa.WAITS) + 1
    assert "HTTP 500" in got.errors[0]["message"] and stored(conn, "ia") == []


def test_a_failed_whole_read_leaves_the_stored_rows(conn: Any, store: DirStore) -> None:
    load(conn, store, "ia")
    before = stored(conn, "ia")
    next_quarter = TODAY + timedelta(days=100)
    got, waited = read(conn, store, Failing(iter([500] * 99)), next_quarter)
    assert got.errors and waited == list(iowa.WAITS)
    assert before and stored(conn, "ia") == before


def test_the_limit_is_one_for_a_run_and_new_for_the_next(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two pages stand for two General Assemblies: only the start of a run gives new tries."""
    monkeypatch.setattr(iowa, "AGAIN_MAX", 1)
    answers = iter([500, 200, 500, 500, 200])

    class Asked:
        def get(self, fetch: Any, url: str, **_: Any) -> base.Fetched:
            return base.Fetched(b"", 0, next(answers), None, None)

    class Fetch:
        class run:
            counts: Counter[str] = Counter()

    state, fetch = iowa.Iowa(_sleep=lambda _: None), Fetch()
    state._asking = Asked()  # type: ignore[assignment]
    state.slices(2023, TODAY)
    assert state._page(fetch, "first").status == 200  # type: ignore[arg-type]
    with pytest.raises(base.SourceError, match="after 1 pages"):
        state._page(fetch, "second")  # type: ignore[arg-type]
    state.slices(2023, TODAY)
    assert state._page(fetch, "third").status == 200  # type: ignore[arg-type]


def test_a_run_asks_again_a_limited_number_of_times(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(iowa, "AGAIN_MAX", 1)
    got, waited = read(conn, store, Failing(iter([500] * 99)))
    assert waited == [10.0]
    assert "after 1 pages asked again" in got.errors[0]["message"] and stored(conn, "ia") == []


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_refusal_is_not_asked_again(conn: Any, store: DirStore, status: int) -> None:
    site = Failing(iter([status] * 99))
    got, waited = read(conn, store, site)
    assert got.errors and not waited
    assert sum(url.endswith(PAGE2) for url in site.asked) == 1
