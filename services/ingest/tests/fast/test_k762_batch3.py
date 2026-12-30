"""K-762 batch 3 (decision 0726): the poll probes of the next fast adapters.

Every probe is checked against payloads recorded once from the real source (rule 14), with a
fake fetcher and a fake clock; no test calls a live source. For each runner a probe was given:

* an unchanged source makes the probe return False — a 304, or the same items with a new
  timestamp in the body;
* a changed source makes it return True;
* the probe sends the validators it holds on the second call (Pennsylvania's Bill History has
  none: the server publishes only the export stamp in Content-Disposition);
* `main([])` is still one cron start, and the probe is only passed for poll mode.

Montana is the one runner of the batch with no probe: its change list is a POST search. The
last test states that.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.nc_ncleg import live as nc_live
from kestrel_ingest.adapters.nc_ncleg import parse as nc_parse
from kestrel_ingest.adapters.ne_legislature import live as ne_live
from kestrel_ingest.adapters.ne_legislature.parse import agenda_url, introduced_url, summary_url
from kestrel_ingest.adapters.ny_nysenate import endpoints as ny_endpoints
from kestrel_ingest.adapters.ny_nysenate import live as ny_live
from kestrel_ingest.adapters.ok_okhouse import live as ok_live
from kestrel_ingest.adapters.ok_okhouse.parse import LIST_URL as OK_LIST_URL
from kestrel_ingest.adapters.or_olis import endpoints as or_endpoints
from kestrel_ingest.adapters.or_olis import live as or_live
from kestrel_ingest.adapters.pa_palegis import live as pa_live
from kestrel_ingest.adapters.pa_palegis import votes as pa_votes
from kestrel_ingest.adapters.pa_palegis.parse import (
    REPORTS_RSS,
    VOTES_RSS,
    history_url,
    session_code,
)
from kestrel_ingest.adapters.pr_sutra import endpoints as pr_endpoints
from kestrel_ingest.adapters.pr_sutra import live as pr_live
from kestrel_ingest.fast import live as fast
from kestrel_ingest.http import RobotsDisallowed

from fast import nc_fixtures as nc
from fast.kit import Recorded, ReplayHttp
from fast.test_k107_ny_db import KEY
from fast.test_k108_pa_db import NOW as PA_NOW
from fast.test_k108_pa_db import STAMP, disposition
from fast.test_k108_pa_db import read as pa_read
from fast.test_k119_or_olis_db import SESSION, T0, T1, changes_at, utc
from fast.test_k148_ne_parse import recorded as ne_recorded
from fast.test_k150_pr_sutra_db import TODAY as PR_TODAY
from fast.test_k150_pr_sutra_db import recorded as pr_recorded
from fast.test_k152_ok_okhouse_db import vote_list, without
from fast.test_k762_poll_mode import RecordingReplay

NC_NOW = datetime(2026, 6, 25, 22, 0, tzinfo=UTC)  # 6 PM Eastern
NC_TODAY = date(2026, 6, 25)
NE_TODAY = date(2026, 4, 9)  # a Thursday with all four lists recorded
NE_BEFORE = date(2026, 4, 8)  # its previous weekday
NY_NOW = datetime(2025, 3, 4, 14, 0, tzinfo=UTC)  # 9 AM in Albany
NY_SHAPE = Path(__file__).resolve().parents[1] / "fixtures" / "ny_nysenate" / "shape"
PC_TODAY = PR_TODAY


# --- North Carolina: the two chambers' action feeds ----------------------------------------------


def nc_routes() -> dict[str, Recorded]:
    return {
        nc_parse.chamber_actions_url(2025, letter, NC_TODAY - nc_live.LOOKBACK, NC_TODAY): Recorded(
            nc.feed(letter, NC_TODAY - nc_live.LOOKBACK, NC_TODAY),
            "application/rss+xml",
            etag=f'"{letter}"',
        )
        for letter in ("H", "S")
    }


def test_the_nc_probe_watches_the_two_chamber_feeds() -> None:
    routes = nc_routes()
    client = RecordingReplay(routes)
    probe = nc_live.ActionsProbe(now=lambda: NC_NOW)
    assert probe(client) is False  # the start run just read them: a baseline
    assert probe(client) is False  # both answer 304
    house = nc_parse.chamber_actions_url(2025, "H", NC_TODAY - nc_live.LOOKBACK, NC_TODAY)
    sent = [one for one in client.sent if one[0] == house]
    assert sent[1][1] == '"H"'  # the validators reach the second call
    # A later post to the House feed (a different recorded day's feed) is a change.
    routes[house] = Recorded(
        nc.feed("H", date(2026, 6, 22), NC_TODAY), "application/rss+xml", etag='"new"'
    )
    assert probe(client) is True


# --- Nebraska: the four day lists ----------------------------------------------------------------


def ne_routes() -> dict[str, Recorded]:
    urls = [
        agenda_url(NE_TODAY),
        introduced_url(NE_TODAY),
        summary_url(NE_TODAY),
        summary_url(NE_BEFORE),
    ]
    return {
        url: Recorded(ne_recorded(url), "text/csv", etag=f'"{i}"') for i, url in enumerate(urls)
    }


def test_the_ne_probe_watches_the_four_lists() -> None:
    routes = ne_routes()
    client = RecordingReplay(routes)
    probe = ne_live.ListsProbe(now=lambda: datetime(2026, 4, 9, 17, 0, tzinfo=UTC))
    assert probe(client) is False
    assert probe(client) is False
    summary = summary_url(NE_TODAY)
    sent = [one for one in client.sent if one[0] == summary]
    assert sent[1][1] is not None  # the ETag reaches the second call
    routes[summary] = Recorded(ne_recorded(summary) + b"\r\n", "text/csv", etag='"new"')
    assert probe(client) is True


# --- New York: the update feed, by its items -----------------------------------------------------


def ny_body(name: str) -> bytes:
    return (NY_SHAPE / name).read_bytes()


def test_the_ny_probe_compares_items_not_the_feed_timestamp() -> None:
    now = ny_live.local_now(NY_NOW)
    public = ny_endpoints.updates(now - ny_live.OVERLAP, now)
    keyed = ny_endpoints.keyed(public, KEY)
    body = ny_body("updates-s1234.json")
    routes = {keyed: Recorded(body, etag='"ny"')}
    client = RecordingReplay(routes)
    probe = ny_live.UpdatesProbe(KEY, now=lambda: NY_NOW)
    assert probe(client) is False  # the start run just read the feed
    assert probe(client) is False  # 304
    assert client.sent[1][1] == '"ny"'  # the ETag reaches the second call

    # The same items under a new per-request timestamp: the bytes move, the feed does not.
    doc = json.loads(body)
    doc["toDateTime"] = "2025-03-04T09:00:00"
    routes[keyed] = Recorded(json.dumps(doc).encode())
    assert probe(client) is False

    # A newly processed item is a change.
    doc["result"]["items"][0]["processedDateTime"] = "2025-03-04T09:01:00.000000"
    routes[keyed] = Recorded(json.dumps(doc).encode())
    assert probe(client) is True


class Refusing:
    """A fetcher whose request fails before any response, as robots.txt or a dropped network
    does, quoting the keyed URL in the error as the real client would."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def get(self, url: str, **kw: Any) -> Any:
        raise self.error


def test_a_robots_or_network_error_never_prints_the_new_york_key() -> None:
    now = ny_live.local_now(NY_NOW)
    keyed = ny_endpoints.keyed(ny_endpoints.updates(now - ny_live.OVERLAP, now), KEY)
    for error in (
        RobotsDisallowed(keyed),
        ConnectionResetError(f"connection reset while reading {keyed}"),
    ):
        probe = ny_live.UpdatesProbe(KEY, now=lambda: NY_NOW)
        with pytest.raises(fast.FetchFailed) as err:
            probe(Refusing(error))
        assert KEY not in str(err.value)
        assert "<key>" in str(err.value)  # the keyed URL was redacted, not merely dropped


def test_the_ny_probe_reports_a_rejected_key() -> None:
    now = ny_live.local_now(NY_NOW)
    keyed = ny_endpoints.keyed(ny_endpoints.updates(now - ny_live.OVERLAP, now), KEY)
    for status in (401, 403):
        client = ReplayHttp({keyed: Recorded(b"", status=status)})
        probe = ny_live.UpdatesProbe(KEY, now=lambda: NY_NOW)
        with pytest.raises(ny_endpoints.KeyRejected) as err:
            probe(client)
        assert KEY not in str(err.value)


# --- Oklahoma: the House vote list ---------------------------------------------------------------


def test_the_ok_probe_watches_the_vote_list() -> None:
    routes = {OK_LIST_URL: Recorded(vote_list(), "text/html", etag='"ok"')}
    client = RecordingReplay(routes)
    probe = ok_live.VotesProbe()
    assert probe(client) is False
    assert probe(client) is False
    assert client.sent[1][1] == '"ok"'
    # A list without its newest roll call is a different list.
    routes[OK_LIST_URL] = Recorded(without(vote_list(), {"OKH01971.TXT"}), "text/html", etag='"b"')
    assert probe(client) is True


# --- Oregon: the first change table --------------------------------------------------------------


def test_the_or_probe_watches_the_first_change_table() -> None:
    now = utc(T0)  # Pacific wall time, as the source stamps its rows
    since = or_live.source_now(now) - or_live.OVERLAP
    table = or_endpoints.CHANGE_TABLES[0]
    url = or_endpoints.changes(table, [SESSION], since)
    routes = {url: Recorded(changes_at(table, since, T0), etag='"or"')}
    client = RecordingReplay(routes)
    probe = or_live.ChangesProbe(now=lambda: now)
    assert probe(client) is False  # no sessions yet: it cannot name the run's URL
    probe.note([SESSION])
    assert probe(client) is False  # the baseline
    assert probe(client) is False  # 304
    assert client.sent[-1][1] == '"or"'
    # A row stamped after the baseline (the concurrence vote) is a change.
    routes[url] = Recorded(changes_at(table, since, T1), etag='"or2"')
    assert probe(client) is True


# --- Pennsylvania: the Bill History HEAD, and the votes feeds ------------------------------------


def test_the_pa_history_probe_reads_the_export_stamp() -> None:
    url = history_url(session_code(PA_NOW.date()))
    routes = {url: Recorded(b"", "application/zip", disposition=disposition(STAMP))}
    client = ReplayHttp(routes)
    probe = pa_live.HistoryProbe(now=lambda: PA_NOW)
    assert probe(client) is False  # the start run just read it
    assert probe(client) is False  # the same export stamp
    assert client.urls == [f"HEAD {url}", f"HEAD {url}"]
    # The server publishes no ETag or Last-Modified, so there is no validator to send: the
    # export stamp in Content-Disposition is the whole check.
    assert routes[url].etag is None and routes[url].last_modified is None
    routes[url] = Recorded(b"", "application/zip", disposition=disposition("202611270630"))
    assert probe(client) is True


def test_the_pa_votes_probe_watches_the_three_feeds() -> None:
    routes = {
        VOTES_RSS["H"]: Recorded(pa_read("votes-h.xml"), "application/xml", etag='"h"'),
        VOTES_RSS["S"]: Recorded(pa_read("votes-s.xml"), "application/xml", etag='"s"'),
        REPORTS_RSS: Recorded(pa_read("reports.xml"), "application/xml", etag='"r"'),
    }
    client = RecordingReplay(routes)
    probe = pa_votes.FeedsProbe()
    assert probe(client) is False
    assert probe(client) is False
    house = [one for one in client.sent if one[0] == VOTES_RSS["H"]]
    assert house[1][1] == '"h"'  # the validators reach the second call
    routes[REPORTS_RSS] = Recorded(pa_read("reports.xml") + b"\n", "application/xml", etag='"new"')
    assert probe(client) is True


# --- Puerto Rico: today's event-date list --------------------------------------------------------


def pr_routes() -> dict[str, Recorded]:
    """The recorded four-page day (165 measures): each page links to the next."""
    return {
        pr_endpoints.event_list(PC_TODAY, PC_TODAY, page): Recorded(
            pr_recorded(f"lists/2026-11-17_2026-11-17-p{page}.html.gz"),
            "text/html",
            etag=f'"p{page}"',
        )
        for page in (1, 2, 3, 4)
    }


def test_the_pr_probe_reads_every_page_of_today_s_list() -> None:
    routes = pr_routes()
    client = RecordingReplay(routes)
    probe = pr_live.MeasuresProbe(now=lambda: datetime(2026, 11, 17, 16, 0, tzinfo=UTC))
    assert probe(client) is False  # the start run just read every page: a baseline
    assert probe(client) is False  # all four answer 304
    last = pr_endpoints.event_list(PC_TODAY, PC_TODAY, 4)
    sent = [one for one in client.sent if one[0] == last]
    assert sent[1][1] == '"p4"'  # page 4's validators reach the second call
    assert [one[0] for one in client.sent[:4]] == [
        pr_endpoints.event_list(PC_TODAY, PC_TODAY, page) for page in (1, 2, 3, 4)
    ]  # the probe followed next_page on the first call


def test_the_pr_probe_sees_a_measure_added_to_the_last_page() -> None:
    routes = pr_routes()
    probe = pr_live.MeasuresProbe(now=lambda: datetime(2026, 11, 17, 16, 0, tzinfo=UTC))
    assert probe(RecordingReplay(routes)) is False
    first = pr_endpoints.event_list(PC_TODAY, PC_TODAY, 1)
    last = pr_endpoints.event_list(PC_TODAY, PC_TODAY, 4)
    # The 2026-11-20 page 4 carries one more measure (163052) than the 2026-11-17 page 4;
    # pages 1 to 3 stay exactly as they were.
    routes[last] = Recorded(
        pr_recorded("lists/2026-11-17_2026-11-20-p4.html.gz"), "text/html", etag='"p4b"'
    )
    client = RecordingReplay(routes)
    assert probe(client) is True  # page 1 is unchanged; the new measure is on page 4
    assert client.sent[0][0] == first and client.sent[-1][0] == last


# --- no arguments is still one cron start --------------------------------------------------------


RUNNERS = [
    (nc_live, "nc-ncleg"),
    (ne_live, "ne-legislature"),
    (ny_live, "ny-nysenate"),
    (ok_live, "ok-okhouse"),
    (or_live, "or-olis"),
    (pa_live, "pa-palegis"),
    (pa_votes, "pa-palegis-votes"),
    (pr_live, "pr-sutra"),
]


def test_main_with_no_arguments_is_one_run_for_every_runner(
    monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setenv("NEW_YORK_API_KEY", KEY)
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_main(argv: list[str], **kw: Any) -> int:
        calls.append((argv, kw))
        return 0

    monkeypatch.setattr(fast, "main", fake_main)
    assert fast.probe_args([]) is None
    for module, source in RUNNERS:
        calls.clear()
        assert module.main([]) == 0, source
        assert calls and calls[0][0] == [], source
        assert calls[0][1]["source"] == source
        assert calls[0][1]["probe"] is not None, source
        assert calls[0][1]["jurisdiction_id"], source


def test_new_york_without_a_key_has_no_probe(monkeypatch: Any, tmp_path: Path, capsys: Any) -> None:
    monkeypatch.delenv("NEW_YORK_API_KEY", raising=False)
    monkeypatch.setenv("OPENSTATES_KEYS_FILE", str(tmp_path / "missing.env"))
    calls: list[Any] = []
    monkeypatch.setattr(fast, "main", lambda *a, **k: calls.append((a, k)) or 0)
    assert ny_live.main([]) == 0
    assert calls == []
    assert "skipped: no key" in capsys.readouterr().out


def test_montana_has_changes_probe(monkeypatch: Any) -> None:
    """K-862 (decision 0772): Montana now polls its change-list POST via ChangesProbe."""
    from kestrel_ingest.adapters.mt_legmt import live as mt_live

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(fast, "main", lambda argv, **kw: calls.append(kw) or 0)
    assert mt_live.main([]) == 0
    assert calls and isinstance(calls[0].get("probe"), mt_live.ChangesProbe)
