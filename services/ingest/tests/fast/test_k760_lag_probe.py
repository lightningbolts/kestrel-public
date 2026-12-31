"""K-760: the lag probe measures a source's change without writing anything (decision 0725).

Recorded or hand-built payloads only (rule 14); a fake fetcher stands in for `PoliteClient`.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.va_lis.live import current_session
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import lag_checks
from kestrel_ingest.fast.lag_checks import (
    CHECKS,
    CONDITIONAL,
    FEED_HEAD,
    NONE,
    Check,
    local_day,
    urls_for,
)
from kestrel_ingest.fast.lag_probe import Probe, read_only
from kestrel_ingest.http import Response
from wa_wslws.conftest import HOST

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
NOW = datetime(2026, 6, 1, 18, 0, tzinfo=UTC)
WA = "ocd-jurisdiction/country:us/state:wa/government"


def body(name: str) -> bytes:
    return (FIXTURES / "k760_lag" / name).read_bytes()


def ny_body(name: str) -> bytes:
    return (FIXTURES / "ny_nysenate" / "shape" / name).read_bytes()


class FakeFetcher:
    """Answers one URL from a queue of `Response`s (the last one repeats) and records when and
    with what headers. `answers` may default to any request for a URL not named. With
    `conditional`, a queued 304 is sent only when the request carries its ETag; otherwise the
    source sends the body again."""

    def __init__(
        self,
        answers: dict[str, list[Response]],
        clock: list[float] | None = None,
        default: Response | None = None,
        conditional: bool = False,
    ):
        self.answers = answers
        self.calls: list[tuple[float, str]] = []
        self.kwargs: list[dict[str, Any]] = []
        self.clock = clock if clock is not None else [0.0]
        self.default = default
        self.conditional = conditional
        self.bodies: dict[str, bytes] = {}

    def _answer(self, url: str, **kw: Any) -> Response:
        self.calls.append((self.clock[0], url))
        queue = self.answers.get(url)
        if queue is None:
            if self.default is None:
                raise KeyError(url)
            resp = self.default
        else:
            resp = queue.pop(0) if len(queue) > 1 else queue[0]
        if resp.status == 304 and self.conditional and kw.get("etag") != resp.etag:
            return Response(url, 200, "text/plain", self.bodies.get(url, b""), resp.etag)
        if resp.status == 200:
            self.bodies[url] = resp.body
        return resp

    def get(self, url: str, **kw: Any) -> Response:
        self.kwargs.append(kw)
        return self._answer(url, **kw)

    def head(self, url: str) -> Response:
        self.kwargs.append({})
        return self._answer(url)


def probe(
    checks: list[Check], fetcher: FakeFetcher, tmp_path: Path, sessions: bool = True, **kw: Any
) -> Probe:
    clock = kw.pop("clock", None) or [0.0]
    return Probe(
        fetcher=fetcher,
        checks=checks,
        out=tmp_path / "probe.jsonl",
        session_lookup=lambda _j, _now: sessions,
        clock=lambda: clock[0],
        sleep=lambda s: clock.__setitem__(0, clock[0] + s),
        **kw,
    )


def conditional_check(url: str = "https://example.gov/list") -> Check:
    return Check("test-source", "j", CONDITIONAL, (url,), None, "test")


def test_a_conditional_check_reads_200_304_and_changed_bytes(tmp_path: Path) -> None:
    url = "https://example.gov/list"
    fetcher = FakeFetcher(
        {
            url: [
                Response(url, 200, "text/plain", b"first", "v1"),
                Response(url, 304, None, b"", "v1"),
                Response(url, 200, "text/plain", b"second", "v2"),
                Response(url, 200, "text/plain", b"second", "v3"),
            ]
        },
        conditional=True,
    )
    p = probe([conditional_check(url)], fetcher, tmp_path)
    lines = [p.check(conditional_check(url), NOW)[0] for _ in range(4)]
    assert [line["changed"] for line in lines] == [False, False, True, False]
    # The source sends 304 only to the request that carries its ETag, so the second line is a
    # 304 only while the probe keeps sending the validator.
    assert [line["status"] for line in lines] == [200, 304, 200, 200]
    assert fetcher.kwargs[0].get("etag") is None
    assert fetcher.kwargs[1]["etag"] == "v1"
    assert [line["status"] for line in p.tick(NOW)] == [200]


def test_a_304_that_omits_validators_keeps_the_last_ones(tmp_path: Path) -> None:
    url = "https://example.gov/list"
    modified = "Mon, 01 Jun 2026 10:00:00 GMT"
    check = Check("test-source", "j", CONDITIONAL, (url,), "last_modified", "test")
    fetcher = FakeFetcher(
        {
            url: [
                Response(url, 200, "text/plain", b"first", "v1", modified),
                Response(url, 304, None, b""),
                Response(url, 304, None, b""),
            ]
        }
    )
    p = probe([check], fetcher, tmp_path)
    first = p.check(check, NOW)[0]
    second = p.check(check, NOW)[0]
    third = p.check(check, NOW)[0]
    assert first["status"] == 200 and second["status"] == third["status"] == 304
    # A 304 without validators must not drop the ones the next poll has to send.
    for kwargs in fetcher.kwargs[1:]:
        assert kwargs == {"etag": "v1", "last_modified": modified}
    # Nor should its line lose the source's own time.
    assert second["source_time"] == third["source_time"] == "2026-06-01T10:00:00+00:00"


def test_a_check_whose_url_moves_with_the_clock_still_spots_a_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("NEW_YORK_API_KEY", "test-key")
    check = lag_checks.check_for("ny-nysenate")
    assert check is not None
    first_at = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    second_at = datetime(2026, 6, 1, 10, 1, tzinfo=UTC)
    first_url = urls_for(check, first_at)[0][1]
    second_url = urls_for(check, second_at)[0][1]
    assert first_url != second_url
    fetcher = FakeFetcher(
        {
            first_url: [
                Response(first_url, 200, "application/json", ny_body("updates-quiet.json"))
            ],
            second_url: [
                Response(second_url, 200, "application/json", ny_body("updates-s1234.json"))
            ],
        }
    )
    p = probe([check], fetcher, tmp_path)
    assert p.check(check, first_at)[0]["changed"] is False
    assert p.check(check, second_at)[0]["changed"] is True


def test_new_york_counts_new_update_items_not_the_body_stamp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("NEW_YORK_API_KEY", "test-key")
    check = lag_checks.check_for("ny-nysenate")
    assert check is not None
    # The real quiet body carries the response's own stamp, which changes every poll.
    quiet_one = json.dumps(
        {**json.loads(ny_body("updates-quiet.json")), "toDateTime": "2026-12-11T10:05:00"}
    ).encode()
    quiet_two = json.dumps(
        {**json.loads(ny_body("updates-quiet.json")), "toDateTime": "2026-12-11T10:10:00"}
    ).encode()
    assert quiet_one != quiet_two
    updates = ny_body("updates-s1234.json")
    url = urls_for(check, NOW)[0][1]
    fetcher = FakeFetcher(
        {
            url: [
                Response(url, 200, "application/json", quiet_one),
                Response(url, 200, "application/json", quiet_two),
                Response(url, 200, "application/json", updates),
                Response(url, 200, "application/json", updates),
            ]
        }
    )
    p = probe([check], fetcher, tmp_path)
    lines = [p.check(check, NOW)[0] for _ in range(4)]
    assert [line["changed"] for line in lines] == [False, False, True, False]
    # The newest update is 10:08 New York wall time on 2025-03-04, EST, so 15:08 UTC.
    assert lines[2]["source_time"] == "2025-03-04T15:08:00+00:00"
    assert "test-key" not in lines[2]["url"]


def test_a_head_check_reports_a_new_stamp_even_with_no_body(tmp_path: Path) -> None:
    url = "https://example.gov/bill-history.zip"
    fetcher = FakeFetcher(
        {
            url: [
                Response(url, 200, None, b"", "v1", disposition="export_20260601010101.zip"),
                Response(url, 200, None, b"", "v1", disposition="export_20260601010101.zip"),
                Response(url, 200, None, b"", "v1", disposition="export_20260601020202.zip"),
            ]
        }
    )
    check = Check("pa", "j", CONDITIONAL, (url,), "zip_stamp", "test", method="head")
    p = probe([check], fetcher, tmp_path)
    seen = [p.check(check, NOW)[0]["changed"] for _ in range(3)]
    assert seen == [False, False, True]


def test_a_feed_head_reads_the_newest_item_and_its_pubdate(tmp_path: Path) -> None:
    url = "https://example.gov/feed"
    fetcher = FakeFetcher(
        {
            url: [
                Response(url, 200, "application/rss+xml", body("rss_before.xml")),
                Response(url, 200, "application/rss+xml", body("rss_after.xml")),
            ]
        }
    )
    check = Check("feed", "j", FEED_HEAD, (url,), "feed_pubdate", "test")
    p = probe([check], fetcher, tmp_path)
    first = p.check(check, NOW)[0]
    second = p.check(check, NOW)[0]
    assert first["item"] == "item-1" and first["changed"] is False
    assert second["item"] == "item-2" and second["changed"] is True
    assert second["source_time"] == "2026-06-01T11:00:00+00:00"


def test_a_house_floor_day_file_reads_action_times(tmp_path: Path) -> None:
    xml = gzip.decompress((FIXTURES / "us_house_floor" / "floor-20261119.xml.gz").read_bytes())
    url = "https://clerk.house.gov/floor/20261119.xml"
    fetcher = FakeFetcher({url: [Response(url, 200, "text/xml", xml)]})
    check = Check("house", "j", CONDITIONAL, (url,), "house_floor_actions", "test")
    line = probe([check], fetcher, tmp_path).check(check, NOW)[0]
    # The recorded day's latest action is 1:27:59 P.M. Eastern, 18:27:59 UTC.
    assert line["source_time"] == "2026-11-19T18:27:59+00:00"


def test_out_of_session_makes_no_request(tmp_path: Path) -> None:
    url = "https://example.gov/list"
    fetcher = FakeFetcher({url: [Response(url, 200, "text/plain", b"first")]})
    p = probe([conditional_check(url)], fetcher, tmp_path, sessions=False)
    assert p.tick(NOW) == []
    assert fetcher.calls == []


def test_day_placeholders_use_the_jurisdiction_time_zone(tmp_path: Path) -> None:
    # 02:00 UTC on June 2 is still June 1 in Washington.
    now = datetime(2026, 6, 2, 2, 0, tzinfo=UTC)
    url = "https://example.gov/{today:%Y%m%d}"
    check = Check("wa", WA, CONDITIONAL, (url,), None, "test")
    fetcher = FakeFetcher({}, default=Response("https://example.gov/20260601", 200, None, b"x"))
    p = probe([check], fetcher, tmp_path)
    p.check(check, now)
    assert fetcher.calls[0][1] == "https://example.gov/20260601"


def test_new_yorks_id_uses_a_colon_so_its_day_is_local() -> None:
    check = lag_checks.check_for("ny-nysenate")
    assert check is not None
    assert check.jurisdiction_id == "ocd-jurisdiction/country:us/state:ny/government"
    # 02:00 UTC on June 2 is still June 1 in New York, so `in_session` gets the local day.
    now = datetime(2026, 6, 2, 2, 0, tzinfo=UTC)
    assert local_day(now, check.jurisdiction_id).date() == date(2026, 6, 1)


def test_a_429_backs_the_host_off(tmp_path: Path) -> None:
    url = "https://example.gov/list"
    clock = [0.0]
    fetcher = FakeFetcher(
        {
            url: [
                Response(url, 429, None, b""),
                Response(url, 200, "text/plain", b"ok", "v1"),
            ]
        },
        clock,
    )
    p = probe([conditional_check(url)], fetcher, tmp_path, clock=clock)
    first = p.check(conditional_check(url), NOW)
    assert first[0]["status"] == 429
    assert p.check(conditional_check(url), NOW) == []  # the host is backed off
    clock[0] += 31
    assert p.check(conditional_check(url), NOW)[0]["status"] == 200
    assert len(fetcher.calls) == 2


def test_no_host_gets_two_requests_within_a_second(tmp_path: Path) -> None:
    urls = ("https://example.gov/a", "https://example.gov/b")
    clock = [0.0]
    fetcher = FakeFetcher({u: [Response(u, 200, "text/plain", b"x")] for u in urls}, clock)
    check = Check("pace", "j", CONDITIONAL, urls, None, "test")
    p = probe([check], fetcher, tmp_path, clock=clock)
    p.check(check, NOW)
    assert len(fetcher.calls) == 2
    assert fetcher.calls[1][0] - fetcher.calls[0][0] >= 1.0


def test_a_min_every_check_waits_its_floor(tmp_path: Path) -> None:
    url = "https://example.gov/big"
    clock = [0.0]
    fetcher = FakeFetcher({url: [Response(url, 200, "text/plain", b"x")]}, clock)
    check = Check("slow", "j", CONDITIONAL, (url,), None, "test", min_every=300)
    p = probe([check], fetcher, tmp_path, clock=clock)
    p.tick(NOW)
    clock[0] += 15
    p.tick(NOW)
    assert len(fetcher.calls) == 1  # 15 s is below its own floor
    clock[0] += 285
    p.tick(NOW)
    assert len(fetcher.calls) == 2


def test_every_adapter_has_a_check() -> None:
    assert lag_checks.check_every_source() == []
    assert {c.source for c in lag_checks.CHECKS} == set(lag_checks.sources())


def test_every_check_url_expands_on_any_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEW_YORK_API_KEY", "test-key")
    dates = (
        datetime(2026, 1, 5, 12, 0, tzinfo=UTC),
        datetime(2026, 12, 31, 3, 0, tzinfo=UTC),
        datetime(2027, 7, 1, 0, 30, tzinfo=UTC),
    )
    for check in CHECKS:
        for now in dates:
            pairs = urls_for(check, now)
            if check.kind == NONE:
                assert pairs == ()
                continue
            assert pairs, check.source
            for public, requested in pairs:
                assert public and requested
                assert "{" not in public and "{" not in requested
                assert "key=" not in public
            if check.source == "ny-nysenate":
                # The key is added to the request URL only, never to the logged one.
                assert "/bills/updates/" in pairs[0][1] and "key=test-key" in pairs[0][1]
            local = local_day(now, check.jurisdiction_id)
            if check.source == "va-lis":
                # The session code, not the calendar year: 2026-12 is the 2027 session.
                assert f"/{current_session(local.date())}/" in pairs[0][0]
            if check.source == "nj-njleg-bills":
                # 2027 is the second year of the 2026-2027 Legislature.
                assert "/2026data/DB2026_TEXT.zip" in pairs[0][0]
            if check.source == "nd-legis":
                expected = "69-2025" if local.year % 2 == 0 else "70-2027"
                assert f"/{expected}/" in pairs[1][0]
            if check.source == "co-leg":
                assert f"{local.year}+Regular+Session" in pairs[0][0]


def test_editions_and_sessions_come_from_the_adapter_helpers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kestrel_ingest.adapters.ia_legis import parse as iowa_parse
    from kestrel_ingest.adapters.nd_legis import parse as nd_parse
    from kestrel_ingest.adapters.oh_solar import parse as ohio_parse
    from kestrel_ingest.adapters.sc_statehouse import parse as sc_parse

    monkeypatch.setattr(ohio_parse, "general_assembly", lambda _day: 901)
    monkeypatch.setattr(iowa_parse, "general_assembly", lambda _day: 902)
    monkeypatch.setattr(sc_parse, "session_year", lambda _day: 2001)
    monkeypatch.setattr(sc_parse, "session_number", lambda _year: 903)
    monkeypatch.setattr(nd_parse, "current_assembly", lambda _day: "904-2005")

    got = lag_checks.values(NOW)
    assert got["ohio_ga"] == 901
    assert got["iowa_ga"] == 902
    assert got["sc_session"] == 903
    assert got["nd_assembly"] == "904-2005"


def test_a_probe_run_writes_no_table_and_no_raw_object(
    conn: Any, scratch_db: str, store: Any, tmp_path: Path
) -> None:
    ensure_state(conn, "wa")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', false,"
        " '2026-01-12', '2026-12-31') on conflict do nothing",
        (WA,),
    )
    conn.commit()
    admin = pg8000.dbapi.connect(
        host=HOST,
        database=scratch_db,
        user="kestrel",
        password="kestrel",
    )
    url = f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/" + scratch_db

    def count(sql: str) -> int:
        cur = admin.cursor()
        cur.execute(sql)
        found = int(cur.fetchone()[0])
        admin.commit()
        return found

    tables = {
        "ingest.runs": "select count(*) from ingest.runs",
        "ingest.raw_objects": "select count(*) from ingest.raw_objects",
        "core.bill_events": "select count(*) from core.bill_events",
        "app.deliveries": "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
    }
    before = {name: count(sql) for name, sql in tables.items()}
    page = "https://example.gov/list"
    fetcher = FakeFetcher({page: [Response(page, 200, "text/plain", b"first", "v1")]})
    # No session_lookup and a real connect URL: the lease, the read-only connection and the
    # session query actually run. Before, the fake lookup meant the probe could not write.
    p = Probe(
        fetcher=fetcher,
        checks=[Check("wa", WA, CONDITIONAL, (page,), None, "t")],
        out=tmp_path / "probe.jsonl",
        connect_url=url,
    )
    try:
        assert len(p.tick(NOW)) == 1
    finally:
        p.close()
    assert fetcher.calls and fetcher.calls[0][1] == page
    assert {name: count(sql) for name, sql in tables.items()} == before
    assert not store.root.exists() or not any(store.root.rglob("*"))
    admin.close()


def test_the_read_only_connection_refuses_a_write(scratch_db: str) -> None:
    url = f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/" + scratch_db
    conn = read_only(url)
    try:
        with pytest.raises(pg8000.dbapi.DatabaseError):
            conn.cursor().execute("create table k760_should_not_exist (id int)")
        conn.rollback()
    finally:
        conn.close()


def test_a_database_error_does_not_end_the_probe(tmp_path: Path) -> None:
    def broken(_j: str, _now: datetime) -> bool:
        raise RuntimeError("database went away")

    page = "https://example.gov/list"
    fetcher = FakeFetcher({page: [Response(page, 200, "text/plain", b"x")]})
    p = Probe(
        fetcher=fetcher,
        checks=[conditional_check(page)],
        out=tmp_path / "probe.jsonl",
        session_lookup=broken,
    )
    assert p.tick(NOW) == []  # the failed lookup is a note, not the end of the run
