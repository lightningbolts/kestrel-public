"""K-495: the Arizona legservice calls go at one a second beside www.azleg.gov's 120-second
Crawl-delay (decision 0545).

The first production backfill (run 69823, 2026-12-05) made one service call every two minutes.
The text worker reads Arizona bill PDFs from www.azleg.gov at robots.txt's `Crawl-delay: 120`
and reserved the host's slot in `ingest.host_pacing` 120 seconds at a time; the service calls
reserved the same slot, so each one waited behind a PDF. These tests hold the service to its
own slot at one call a second, and the PDFs to their 120 seconds. Nothing calls the live service:
the opener answers with a recorded body, and sleeps are recorded, not slept.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest import http
from kestrel_ingest.adapters.az_legservice import endpoints
from kestrel_ingest.http import PoliteClient
from wa_wslws.conftest import HOST, scratch_db  # noqa: F401  (pytest fixture)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "az_legservice"
CRAWL_DELAY = 120.0  # www.azleg.gov's robots.txt, every agent


class _Answer:
    status = 200

    def __init__(self, body: bytes) -> None:
        self._body = body

    class headers:  # noqa: N801  (the attribute urllib's answer has)
        @staticmethod
        def get_content_type() -> str:
            return "text/xml"

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *_: object) -> None:
        pass


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Every sleep this thread's pacing asks for, recorded instead of slept. Other threads (the
    pacing connection's reaper) sleep as before."""
    seen: list[float] = []
    real, me = time.sleep, threading.get_ident()

    def sleep(seconds: float) -> None:
        if threading.get_ident() == me:
            seen.append(float(seconds))
        else:
            real(seconds)

    monkeypatch.setattr(http.time, "sleep", sleep)
    return seen


def _service(*, robots_read: bool = True) -> endpoints.AzLegHttp:
    body = (FIXTURES / "Sessions.xml").read_bytes()
    client = endpoints.AzLegHttp(
        "Kestrel/test", "test-user", "not-a-real-password", opener=lambda r, t: _Answer(body)
    )
    if robots_read:
        # As if the same client had read www.azleg.gov's robots.txt for another page.
        client._intervals[endpoints.HOST] = CRAWL_DELAY
    return client


def _pdf_reader() -> PoliteClient:
    """The text worker's client after it read robots.txt: www.azleg.gov at 120 seconds."""
    client = PoliteClient("Kestrel/test", min_interval=1.0)
    client._intervals[endpoints.HOST] = CRAWL_DELAY
    return client


def test_two_calls_are_a_second_apart_not_the_crawl_delay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    client = _service()
    client.call(endpoints.SESSIONS)
    client.call(endpoints.BILLS_BY_SESSION, {"SessionID": 131})
    assert client.interval(endpoints.PACING_KEY) == 1.0
    assert sleeps and max(sleeps) <= 1.0 + 1e-6
    assert sum(sleeps) >= 0.5  # still paced: the second call waited for its second


def test_the_service_never_goes_faster_than_one_call_a_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    client = endpoints.AzLegHttp(
        "Kestrel/test",
        "test-user",
        "not-a-real-password",
        min_interval=0.1,
        opener=lambda r, t: _Answer(b"<x/>"),
    )
    assert client.interval(endpoints.PACING_KEY) >= 1.0
    assert client.interval(endpoints.HOST) >= 1.0


def test_other_azleg_pages_keep_the_crawl_delay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleeps: list[float]
) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    client = _service()
    client.call(endpoints.SESSIONS)
    assert client.interval(endpoints.HOST) == CRAWL_DELAY
    client._wait(endpoints.HOST)
    client._wait(endpoints.HOST)
    assert max(sleeps) == pytest.approx(CRAWL_DELAY, abs=1.0)


@pytest.fixture
def shared_pacing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scratch_db: str,  # noqa: F811  (the fixture imported above)
) -> Iterator[None]:
    monkeypatch.setattr(http, "_pacing", None)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    monkeypatch.setenv("KESTREL_SHARED_PACING", "1")
    monkeypatch.setenv(
        "KESTREL_NORMALIZER_DATABASE_URL",
        f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{scratch_db}",
    )
    try:
        yield
    finally:
        held: Any = http._pacing
        if held is not None:
            held.close()
        http._pacing = None


def test_a_pdf_reserved_at_the_crawl_delay_does_not_hold_up_the_service(
    shared_pacing: None, sleeps: list[float]
) -> None:
    """Run 69823: the text worker holds www.azleg.gov's shared slot 120 seconds ahead, and the
    service's next call must still go about a second after its last."""
    pdfs, service = _pdf_reader(), _service(robots_read=False)
    pdfs._wait(endpoints.HOST)  # a PDF: the host's slot is now 120 seconds ahead
    sleeps.clear()
    service.call(endpoints.SESSIONS)
    service.call(endpoints.BILLS_BY_SESSION, {"SessionID": 131})
    assert max(sleeps, default=0.0) < 2.0
    # The PDFs keep their 120 seconds: the next one waits for its slot.
    sleeps.clear()
    pdfs._wait(endpoints.HOST)
    assert max(sleeps) > CRAWL_DELAY - 5
