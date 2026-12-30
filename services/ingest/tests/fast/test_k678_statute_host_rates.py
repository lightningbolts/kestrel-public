"""K-678: state code sites with no Crawl-delay fetch at 4 requests a second (decision 0677).

No network and no database: the pacing is read from `PoliteClient`, and `fetch_all` runs with a
stand-in fetch.
"""

from __future__ import annotations

import threading
import time

import pytest
from kestrel_ingest import http
from kestrel_ingest.statutes import parallel
from kestrel_ingest.statutes.states import FetchUnit

FAST = ["mca.legmt.gov", "legis.la.gov", "webserver.rilegislature.gov", "www.ksrevisor.gov"]


def test_the_approved_code_sites_fetch_at_four_a_second(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KESTREL_HOST_RATES", raising=False)
    client = http.PoliteClient("Kestrel/test")
    for host in FAST:
        assert client.interval(host) == pytest.approx(0.25)
    # Sites whose robots.txt asks for a delay are not on the list, and a Crawl-delay still wins.
    for host in ("www.azleg.gov", "law.lis.virginia.gov", "gc.nh.gov", "www.ilga.gov"):
        assert host not in http.HOST_RATES
        assert client.interval(host) == 1.0
    client._intervals["legis.la.gov"] = 10.0
    assert client.interval("legis.la.gov") == 10.0


def test_a_rated_host_gets_three_lanes_and_others_one() -> None:
    assert parallel.lanes("legis.la.gov") == 3
    assert parallel.lanes("legislation.nysenate.gov") == 3  # under the API's 4 at once
    assert parallel.lanes("gc.nh.gov") == 1
    assert parallel.lanes("legis.la.gov", {"legis.la.gov": 1.5}) == 1


def test_a_rated_host_fetches_every_unit_once_on_three_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KESTREL_HOST_RATES", raising=False)
    units = [FetchUnit(url=f"https://legis.la.gov/{i}", kind="x") for i in range(30)]
    units += [FetchUnit(url=f"https://gc.nh.gov/{i}", kind="x") for i in range(5)]
    threads: dict[str, set[str]] = {"legis.la.gov": set(), "gc.nh.gov": set()}
    lock = threading.Lock()

    def fetch_one(unit: FetchUnit) -> str:
        time.sleep(0.01)
        with lock:
            threads[unit.host].add(threading.current_thread().name)
        return unit.url

    got = [result for _, result in parallel.fetch_all(units, fetch_one)]
    assert sorted(got) == sorted(u.url for u in units)
    assert len(threads["legis.la.gov"]) == 3
    assert len(threads["gc.nh.gov"]) == 1
