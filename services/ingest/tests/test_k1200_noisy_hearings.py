"""K-1200 (decision 0975): hearing pages that differ only in noise are not stored again.

Idaho (`?ver=<unix time>` on assets), Colorado (`csrf-token`), Arkansas (`expires` and the form
token), Wisconsin (`<meta name="server">`) and the New York Assembly (`?v=<random>` on
stylesheets) answer with a new value on every fetch. Each test replays K-510 to K-514's fixtures
twice: the second time with only fresh noise, which stores no page, then with fresh noise and one
real change, which stores the page again.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import timedelta
from typing import Any

import pytest
import test_k510_ny_hearings as NYT
import test_k512_co_hearings as COT
import test_k512_wi_hearings as WIT
import test_k514_ar_hearings as ART
import test_k514_id_hearings as IDT
from fast.kit import count
from kestrel_ingest.adapters.wi_legis import hearings as wi_hearings
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

_FIXTURES = (_conn, _scratch_db, _store)

# The noise of each source, as the source sends it: group 1 is the value that changes.
NOISE = [
    re.compile(rb"\?ver=(\d{10})['\"]"),
    re.compile(rb'<meta name="csrf-token" content="([^"]+)"'),
    re.compile(rb'<meta http-equiv="expires" content="([^"]+)"'),
    re.compile(rb'name="__RequestVerificationToken" type="hidden" value="([^"]+)"'),
    re.compile(rb'<meta name="server" content="([^"]+)"'),
    re.compile(rb'\.css\?v=(\d+)"'),
]
FRESH = {
    0: b"1799999999",
    1: b"Fresh-Csrf_9",
    2: b"Tue, 08 Dec 2026 10:11:12 GMT",
    3: b"CfDJ8fresh",
    4: b"VPRO-WWW-09",
    5: b"987654321",
}


@pytest.fixture()
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture()
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


@pytest.fixture()
def scratch_db(request: pytest.FixtureRequest) -> str:
    return str(request.getfixturevalue("_scratch_db"))


def fresh_noise(body: bytes) -> bytes:
    for i, noise in enumerate(NOISE):

        def swap(m: re.Match[bytes], i: int = i) -> bytes:
            whole = m.group(0)
            return whole[: m.start(1) - m.start(0)] + FRESH[i] + whole[m.end(1) - m.start(0) :]

        body = noise.sub(swap, body)
    return body


class Noisy:
    """A recorded client whose answers carry fresh noise, and `edit(url, body)` when given."""

    def __init__(self, inner: Any, edit: Any = None) -> None:
        self.inner, self.edit, self.noisy = inner, edit, 0

    def get(self, url: str, **kw: Any) -> Any:
        resp = self.inner.get(url, **kw)
        body = fresh_noise(resp.body)
        self.noisy += body != resp.body
        if self.edit is not None:
            body = self.edit(url, body)
        return dataclasses.replace(resp, body=body)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def raws(db: Any) -> int:
    return count(db, "select count(*) from ingest.raw_objects")


def check(db: Any, run: Any, client: Any, seed_page_edit: Any, later: Any) -> None:
    """Run, run again with fresh noise (nothing stored), then with noise and a real change
    (stored)."""
    first = run(client())
    assert first.status == "succeeded", first.errors
    stored = raws(db)
    quiet = Noisy(client())
    again = run(quiet, later(5))
    assert again.status == "succeeded", again.errors
    assert quiet.noisy > 0, "the replayed pages carry this source's noise"
    assert raws(db) == stored
    real = run(Noisy(client(), seed_page_edit), later(10))
    assert real.status == "succeeded", real.errors
    assert raws(db) > stored


def bump_title(url: str, body: bytes) -> bytes:
    """One real character changed in the page (its title)."""
    return body.replace(b"</title>", b"!</title>", 1)


def test_idaho_committee_pages(db: Any, raw: LocalRawStore) -> None:
    IDT.seed(db)
    full = IDT.fixture("committee-2026-HJUD")
    # K-514's page keeps the title and two agenda links; the recorded asset tags go first.
    assets = b"".join(
        re.findall(rb"<link rel='stylesheet'[^>]*>|<script id=\"[^\"]*\" src=\"[^\"]*\"", full)
    )
    page = assets + IDT.keep_agendas(full, [IDT.PAST, IDT.FUTURE])
    check(
        db,
        lambda http, now=IDT.NOW: IDT.run(db, raw, http, now),
        lambda: IDT.IdReplay(page),
        bump_title,
        lambda m: IDT.NOW + timedelta(minutes=m),
    )


def test_colorado_schedule(db: Any, raw: LocalRawStore) -> None:
    COT.seed(db)
    schedule = COT.rows(COT.fixture("schedule.html"), COT.JBC)
    check(
        db,
        lambda http, now=COT.NOW: COT.run(db, raw, http, now),
        lambda: COT.routes(schedule),
        bump_title,
        lambda m: COT.NOW + timedelta(minutes=m),
    )


def test_arkansas_calendar(db: Any, raw: LocalRawStore) -> None:
    ART.seed(db)
    body = ART.keep(
        ART.fixture(ART.SCHEDULE),
        [("2025-02-17", "EDUCATION COMMITTEE"), ("2025-02-19", "AGRICULTURE")],
    )
    check(
        db,
        lambda http, now=ART.NOW: ART.run(db, raw, http, now),
        lambda: ART.routes(body),
        bump_title,
        lambda m: ART.NOW + timedelta(minutes=m),
    )


def test_wisconsin_week(db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wi_hearings, "LIVE_WEEKS", 1)
    WIT.seed(db)
    check(
        db,
        lambda http, now=WIT.NOW: WIT.run(db, raw, http, now),
        lambda: WIT.routes({WIT.PAST: "2026-01-05"}),
        bump_title,
        lambda m: WIT.NOW + timedelta(minutes=m),
    )


def test_new_york_assembly_calendar(db: Any, raw: LocalRawStore) -> None:
    NYT.seed(db)
    check(
        db,
        lambda http, now=NYT.NOW: NYT.run(db, raw, http, now),
        lambda: NYT.routes("calendar-one.html"),
        bump_title,
        lambda m: NYT.NOW + timedelta(minutes=m),
    )
