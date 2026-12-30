"""K-1200 (decision 0975): Florida hearing pages that differ only in their form tokens are not
stored again; everything else runs as before.

The House pages carry a new `__VIEWSTATE` on every answer and the Senate pages a new
`__RequestVerificationToken`. Storage only: every page is still parsed, and a notice is still
committed whenever its SHA-256 differs from the last one read. Fixtures and helpers are K-510's.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.fl_flhouse import hearings
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from test_k510_fl_hearings import H15112, NOW, hearing, routes, run, seed
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

_FIXTURES = (_conn, _scratch_db, _store)
_STATE = re.compile(rb'(name="__VIEWSTATE" id="__VIEWSTATE" value=")[^"]+(")')
_TOKEN = re.compile(rb'(name="__RequestVerificationToken" type="hidden" value=")[^"]+(")')
NOTICE = hearings.HOUSE_NOTICE.format(identifier="15112")


@pytest.fixture()
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture()
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


@pytest.fixture()
def scratch_db(request: pytest.FixtureRequest) -> str:
    return str(request.getfixturevalue("_scratch_db"))


def noisy(http: ReplayHttp, n: int, edit: Any = None) -> ReplayHttp:
    """The same pages with fresh form tokens, as the sites send them, and `edit(url, body)`."""
    out: dict[str, Recorded] = {}
    for url, rec in http.routes.items():
        body = _STATE.sub(rb"\g<1>" + b"Rk%dVIEW+/=" % n + rb"\g<2>", rec.body)
        body = _TOKEN.sub(rb"\g<1>" + b"tok-%d_x" % n + rb"\g<2>", body)
        if edit is not None:
            body = edit(url, body)
        out[url] = Recorded(body, rec.media_type, rec.etag)
    return ReplayHttp(out)


def raws(db: Any) -> int:
    return count(db, "select count(*) from ingest.raw_objects")


def house_notices(http: ReplayHttp) -> int:
    """House notices read in a run (each is read again on every replayed day; only the first read
    of a run sees a new SHA-256, as before)."""
    return len({u for u in http.urls if "meetingnotice.aspx" in u})


def test_fresh_tokens_alone_store_nothing_and_still_commit(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    first = run(db, raw, routes())
    assert first.status == "succeeded", first.errors
    stored = raws(db)
    http = noisy(routes(), 1)
    again = run(db, raw, http, NOW + timedelta(minutes=5))
    assert again.status == "succeeded", again.errors
    assert raws(db) == stored  # no page and no notice stored again
    # Each House notice's SHA-256 moved, so it is parsed and committed as before, against the
    # last stored copy.
    assert again.counts["notices_not_stored"] == house_notices(http) > 0
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_real_change_beside_the_noise_is_stored_and_committed(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    run(db, raw, routes())
    stored = raws(db)

    def drop_one_bill(url: str, body: bytes) -> bytes:
        return re.sub(rb"HB\s*885\b", b"HB 9885", body) if url == NOTICE else body

    later = run(db, raw, noisy(routes(), 2, drop_one_bill), NOW + timedelta(minutes=5))
    assert later.status == "succeeded", later.errors
    assert "HB 885" not in hearing(db, H15112)[4]
    assert raws(db) == stored + 1  # the changed notice


def test_a_bill_loaded_after_its_meeting_is_linked(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    cur = db.cursor()
    cur.execute("delete from core.bills where identifier = 'HB 885'")
    db.commit()
    run(db, raw, routes())
    assert "HB 885" not in hearing(db, H15112)[4]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " select jurisdiction_id, id, 'fl-lower', 'HB', 885, 'HB 885', 'T', 'in_committee',"
        " '\\x00', now() from core.sessions where identifier = '2026'"
    )
    db.commit()
    run(db, raw, noisy(routes(), 3), NOW + timedelta(minutes=5))
    assert "HB 885" in hearing(db, H15112)[4]


def test_a_cancelled_meeting_that_returns_is_scheduled_again(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    before = datetime(2026, 2, 9, 15, 0, tzinfo=UTC)
    run(db, raw, routes(day=before.date()), before)
    assert hearing(db, H15112)[0] == "scheduled"
    gone = datetime(2026, 2, 10, 13, 0, tzinfo=UTC)
    run(db, raw, noisy(routes("house-schedule-15127.html", day=date(2026, 2, 10)), 4), gone)
    assert hearing(db, H15112)[0] == "cancelled"
    back = run(db, raw, noisy(routes(day=date(2026, 2, 10)), 5), gone + timedelta(minutes=5))
    assert back.status == "succeeded", back.errors
    assert hearing(db, H15112)[0] == "scheduled"
