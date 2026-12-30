"""K-762 batch 2 (decision 0726): a probe for each of the next fast adapters.

Every probe is driven by a fake fetcher and a fake clock, never a live call. For each runner
the checks are the same:

* an unchanged source makes the probe return False: a 304, or the same body/items again;
* a changed source returns True;
* the probe sends the validators it holds on its second call;
* `main` with no poll arguments still takes the old one-run path.

The payloads are the adapters' recorded fixtures (rule 14); a 304 or a "not found" page is
built by hand where the source does not answer one in the recording.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from kestrel_ingest.adapters.ky_lrc import live as ky
from kestrel_ingest.adapters.ky_lrc.parse import page_url as ky_page
from kestrel_ingest.adapters.la_legis import endpoints as la_ep
from kestrel_ingest.adapters.la_legis import live as la
from kestrel_ingest.adapters.md_mgaleg import live as md
from kestrel_ingest.adapters.me_legislature import live as me
from kestrel_ingest.adapters.mi_legislature import live as mi
from kestrel_ingest.adapters.mn_legislature import actions as mn_actions
from kestrel_ingest.adapters.mn_legislature import live as mn_live
from kestrel_ingest.adapters.mo_legislature import endpoints as mo_ep
from kestrel_ingest.adapters.mo_legislature import journal as mo_journal
from kestrel_ingest.adapters.mo_legislature import live as mo_live
from kestrel_ingest.adapters.ms_billstatus import live as ms
from kestrel_ingest.adapters.ms_billstatus.parse import listing_url as ms_listing
from kestrel_ingest.http import Response
from test_k350_mo_journal_db import fixture as moj_fixture
from test_k350_mo_journal_db import routes as mo_journal_routes
from test_mn_legislature import fixture as mn_fixture

from fast import la_fixtures as fx
from fast import md_kit as k
from fast.kit import Recorded, ReplayHttp
from fast.test_k111_mi_db import feed as mi_feed
from fast.test_k111_mi_db import read as mi_read
from fast.test_k124_ms_billstatus_db import LM as MS_LM
from fast.test_k124_ms_billstatus_db import recorded_routes as ms_routes
from fast.test_k125_ky_lrc_db import fixture as ky_fixture
from fast.test_k125_ky_lrc_db import routes as ky_routes
from fast.test_k126_mo_db import MAY14, NOON_MAY14
from fast.test_k126_mo_db import routes as mo_routes
from fast.test_k130_mn_revisor_db import DAY as MN_DAY
from fast.test_k130_mn_revisor_db import journal_routes as mn_journal_routes
from fast.test_k139_me_db import LIVE_AT as ME_LIVE
from fast.test_k139_me_db import body as me_body
from fast.test_k139_me_db import replay as me_replay


# The probe clock (K-762's): the wall clock moves with the fake monotonic clock.
class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class Wall:
    def __init__(self, base: datetime, clock: Clock) -> None:
        self.base = base
        self.clock = clock

    def __call__(self) -> datetime:
        return self.base + timedelta(seconds=self.clock())


class RecordingReplay(ReplayHttp):
    """A replay client that records the validators every conditional GET sent."""

    def __init__(self, routes: dict[str, Recorded]) -> None:
        super().__init__(routes)
        self.sent: list[tuple[str, str | None, str | None]] = []

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        **kw: Any,
    ) -> Any:
        self.sent.append((url, etag, last_modified))
        return super().get(url, etag=etag, last_modified=last_modified, **kw)


def second_sent(client: RecordingReplay, url: str) -> tuple[str | None, str | None]:
    calls = [one for one in client.sent if one[0] == url]
    assert len(calls) >= 2, calls
    return calls[1][1], calls[1][2]


class RotatingEtag(RecordingReplay):
    """A replay client whose ETag moves on every answer, as Mississippi's does: only a request
    carrying If-Modified-Since gets a 304. Sending the last ETag gets a 200 with the same bytes."""

    def __init__(self, routes: dict[str, Recorded], rotating: set[str]) -> None:
        super().__init__(routes)
        self.rotating = rotating
        self.turn = 0
        self.answers: list[tuple[str, int]] = []

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        **kw: Any,
    ) -> Any:
        self.sent.append((url, etag, last_modified))
        recorded = self.routes[url]
        if url in self.rotating and etag:
            # If-None-Match is always stale: a 200 with the same bytes and a new tag.
            self.turn += 1
            self.answers.append((url, recorded.status))
            return Response(
                url,
                recorded.status,
                recorded.media_type,
                recorded.body,
                f'"rot-{self.turn}"',
                recorded.last_modified,
                recorded.disposition,
            )
        if (etag and recorded.etag == etag) or (
            last_modified and recorded.last_modified == last_modified
        ):
            self.answers.append((url, 304))
            return Response(url, 304, None, b"", recorded.etag, recorded.last_modified)
        self.turn += 1
        tag = f'"rot-{self.turn}"' if url in self.rotating else recorded.etag
        self.answers.append((url, recorded.status))
        return Response(
            url,
            recorded.status,
            recorded.media_type,
            recorded.body,
            tag,
            recorded.last_modified,
            recorded.disposition,
        )


# --- Kentucky: the two proceedings pages ----------------------------------------------------------


def test_ky_probe_reads_the_proceedings() -> None:
    probe = ky.ProceedingsProbe()
    probe.note("26RS")
    client = RecordingReplay(ky_routes())
    assert probe(client) is False  # the start run's baseline
    assert probe(client) is False  # still the same bytes
    url = ky_page("26RS", "proceedings_House.html")
    client.routes[url] = Recorded(ky_fixture("proceedings_House.html") + b"\n", "text/html")
    assert probe(client) is True
    assert probe(client) is False


def test_ky_probe_sends_the_validators_it_holds() -> None:
    probe = ky.ProceedingsProbe()
    probe.note("26RS")
    url = ky_page("26RS", "proceedings_House.html")
    routes = ky_routes()
    routes[url] = Recorded(ky_fixture("proceedings_House.html"), "text/html", etag='"p"')
    client = RecordingReplay(routes)
    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, url) == ('"p"', None)


# --- Louisiana: the daily PDFs and the bill list --------------------------------------------------


def test_la_probe_reads_the_daily_pdfs_and_the_bill_list() -> None:
    clock = Clock()
    probe = la.LiveProbe(now=Wall(datetime(2026, 5, 12, 22, 0, tzinfo=UTC), clock))
    probe.note([la.Session("2026", "26RS", date(2026, 3, 9), date(2026, 6, 1))])
    routes = fx.routes(date(2026, 5, 12), posted=("h0512", "s0512"))
    client = RecordingReplay(routes)
    assert probe(client) is False  # the start run's baseline, 304s on the PDFs
    assert probe(client) is False
    url = la_ep.bill_search("26RS")
    client.routes[url] = Recorded(routes[url].body + b" ", "text/html")
    assert probe(client) is True


def test_la_probe_sends_the_pdf_validators_it_holds() -> None:
    clock = Clock()
    probe = la.LiveProbe(now=Wall(datetime(2026, 5, 12, 22, 0, tzinfo=UTC), clock))
    probe.note([la.Session("2026", "26RS", date(2026, 3, 9), date(2026, 6, 1))])
    routes = fx.routes(date(2026, 5, 12), posted=("h0512", "s0512"))
    client = RecordingReplay(routes)
    assert probe(client) is False
    assert probe(client) is False
    url = la_ep.daily_actions("26RS", "h", date(2026, 5, 12))
    assert second_sent(client, url) == (routes[url].etag, routes[url].last_modified)


# --- Maryland: the master list's conditional GET --------------------------------------------------


def test_md_probe_reads_the_master_list() -> None:
    clock = Clock()
    probe = md.MasterProbe(now=Wall(datetime(2026, 2, 6, 17, 0, tzinfo=UTC), clock))
    url = k.master_url()
    client = RecordingReplay(
        {url: Recorded(json.dumps(k.master()).encode(), "application/json", etag='"list-1"')}
    )
    assert probe(client) is False  # the start run's baseline
    assert probe(client) is False  # a 304
    client.routes[url] = Recorded(
        json.dumps(k.master(("HB0001",))).encode(), "application/json", etag='"list-2"'
    )
    assert probe(client) is True


def test_md_probe_sends_the_validators_it_holds() -> None:
    clock = Clock()
    probe = md.MasterProbe(now=Wall(datetime(2026, 2, 6, 17, 0, tzinfo=UTC), clock))
    url = k.master_url()
    client = RecordingReplay(
        {url: Recorded(json.dumps(k.master()).encode(), "application/json", etag='"list-1"')}
    )
    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, url) == ('"list-1"', None)


def test_md_probe_triggered_run_reads_the_master_list(conn: Any, store: Any) -> None:
    sitting = datetime(2026, 2, 6, 17, 0, tzinfo=UTC)  # noon in Annapolis, in session
    first = md.run_live(conn, k.source(), store, now=sitting)
    assert first is not None and first.status == "succeeded", first and first.errors
    # The probe sees a republished list. The run it opens must read the list at once, even
    # though MASTER_EVERY has not passed since the last read.
    restamped = [{**r, "StatusCurrentAsOf": "2026-02-06T17:01:00"} for r in k.master()]
    http = k.source(records=restamped, etag='"list-2"')
    probe = md.MasterProbe(now=Wall(sitting + timedelta(minutes=2), Clock()))
    assert probe(k.source()) is False  # the start run's baseline
    assert probe(http) is True
    http.urls.clear()
    result = md._probe_run(conn, http, store, probe, now=sitting + timedelta(minutes=2))
    assert k.master_url() in http.urls
    assert result is not None and result.counts["master_bills"] == len(k.SAMPLE)


# --- Maine: the three change lists ----------------------------------------------------------------


def test_me_probe_reads_the_change_lists() -> None:
    clock = Clock()
    probe = me.FeedProbe(now=Wall(ME_LIVE, clock))
    # The cursor has read everything through these ids: the two "after" lists are empty.
    probe.note(me.State(stamp_id=340819, rollcall_id=15989))
    http = me_replay("stamps-quiet", "rollcalls-quiet", "governor-live")
    client = RecordingReplay(http.routes)
    assert probe(client) is False  # empty lists; the governor's list baseline
    assert probe(client) is False  # the same empty lists and governor list


def test_me_probe_sees_rows_posted_after_a_moved_cursor() -> None:
    clock = Clock()
    probe = me.FeedProbe(now=Wall(ME_LIVE, clock))
    # The run advanced the cursor to these ids, and the probe has not seen their URLs before.
    # A row already posted at the new "after" URL is a change on the first read, not a baseline.
    probe.note(me.State(stamp_id=340819, rollcall_id=15989))
    routes = me_replay("stamps-quiet", "rollcalls-quiet", "governor-live").routes
    routes[me.endpoints.stamps_after(340819)] = Recorded(me_body("stamps-live"), "application/json")
    client = RecordingReplay(routes)
    assert probe(client) is True


def test_me_probe_sends_the_governor_validators_it_holds() -> None:
    clock = Clock()
    probe = me.FeedProbe(now=Wall(ME_LIVE, clock))
    probe.note(me.State(stamp_id=340819, rollcall_id=15989))
    today = me.local_today(ME_LIVE)
    url = me.endpoints.governor_since(today - me.GOVERNOR_WINDOW)
    routes = me_replay("stamps-quiet", "rollcalls-quiet", "governor-live").routes
    routes[url] = Recorded(me_body("governor-live"), "application/json", etag='"gov"')
    client = RecordingReplay(routes)
    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, url) == ('"gov"', None)


# --- Michigan: the item list, not a new build's stamp ---------------------------------------------


def test_mi_probe_ignores_a_new_build_with_the_same_items() -> None:
    probe = mi.FeedProbe()
    client = RecordingReplay({mi.FEED_URL: mi_feed()})
    assert probe(client) is False  # the start run's baseline
    assert probe(client) is False  # a 304
    client.routes[mi.FEED_URL] = mi_feed(built="Wed, 25 Nov 2026 11:03:48 GMT")
    assert probe(client) is False  # a new lastBuildDate, the same items
    changed = mi_read("feed.xml.gz").replace(
        b"REFERRED TO COMMITTEE ON LOCAL GOVERNMENT",
        b"REFERRED TO COMMITTEE ON LOCAL GOVERNMENT (substitute)",
    )
    client.routes[mi.FEED_URL] = Recorded(changed, "text/xml", etag='"items"')
    assert probe(client) is True


def test_mi_probe_sends_the_validators_it_holds() -> None:
    probe = mi.FeedProbe()
    client = RecordingReplay({mi.FEED_URL: mi_feed()})
    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, mi.FEED_URL) == (
        client.routes[mi.FEED_URL].etag,
        client.routes[mi.FEED_URL].last_modified,
    )


# --- Minnesota votes: the two lists every pass reads first ----------------------------------------


def test_mn_votes_probe_reads_the_two_lists() -> None:
    routes = {
        mn_live.HOUSE_SUMMARY_URL: Recorded(
            mn_fixture("house/sessions.html.gz"), "text/html", etag='"h"'
        ),
        mn_live.JOURNAL_LIST_URL: Recorded(
            mn_fixture("senate/journal-list.html.gz"), "text/html", etag='"s"'
        ),
    }
    probe = mn_live.ListsProbe()
    client = RecordingReplay(routes)
    assert probe(client) is False
    assert probe(client) is False  # both answer 304
    client.routes[mn_live.JOURNAL_LIST_URL] = Recorded(
        routes[mn_live.JOURNAL_LIST_URL].body + b"<!-- a new journal -->",
        "text/html",
        etag='"s2"',
    )
    assert probe(client) is True


def test_mn_votes_probe_sends_the_validators_it_holds() -> None:
    routes = {
        mn_live.HOUSE_SUMMARY_URL: Recorded(
            mn_fixture("house/sessions.html.gz"), "text/html", etag='"h"'
        ),
        mn_live.JOURNAL_LIST_URL: Recorded(
            mn_fixture("senate/journal-list.html.gz"), "text/html", etag='"s"'
        ),
    }
    probe = mn_live.ListsProbe()
    client = RecordingReplay(routes)
    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, mn_live.JOURNAL_LIST_URL) == ('"s"', None)


def test_mn_votes_probe_reads_the_house_vote_list() -> None:
    body = mn_fixture("house/list-302.json.gz")
    routes = {
        mn_live.HOUSE_SUMMARY_URL: Recorded(
            mn_fixture("house/sessions.html.gz"), "text/html", etag='"h"'
        ),
        mn_live.JOURNAL_LIST_URL: Recorded(
            mn_fixture("senate/journal-list.html.gz"), "text/html", etag='"s"'
        ),
        mn_live.HOUSE_LIST_URL: Recorded(body, "application/json"),
    }
    probe = mn_live.ListsProbe()
    probe.note({"2025-2026": 302})
    client = RecordingReplay(routes)
    assert probe(client) is False  # the three lists' baselines
    assert probe(client) is False  # the same bytes, including the vote-list POST
    client.routes[mn_live.HOUSE_LIST_URL] = Recorded(body + b" ", "application/json")
    assert probe(client) is True


# --- Minnesota actions: the two journal indexes ---------------------------------------------------


def test_mn_actions_probe_reads_the_journal_indexes() -> None:
    routes = mn_journal_routes(MN_DAY)
    probe = mn_actions.JournalsProbe()
    client = RecordingReplay(routes)
    assert probe(client) is False
    assert probe(client) is False  # both answer 304
    client.routes[mn_actions.JOURNAL_LIST_URL] = Recorded(
        routes[mn_actions.JOURNAL_LIST_URL].body + b"\n", "text/html", etag='"s2"'
    )
    assert probe(client) is True


def test_mn_actions_probe_sends_the_validators_it_holds() -> None:
    routes = mn_journal_routes(MN_DAY)
    probe = mn_actions.JournalsProbe()
    client = RecordingReplay(routes)
    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, mn_actions.JOURNAL_LIST_URL) == (
        routes[mn_actions.JOURNAL_LIST_URL].etag,
        routes[mn_actions.JOURNAL_LIST_URL].last_modified,
    )


# --- Missouri: the Senate's daily action pages ----------------------------------------------------


def test_mo_probe_reads_todays_and_yesterdays_senate_pages() -> None:
    clock = Clock()
    probe = mo_live.DailyActionsProbe(now=Wall(NOON_MAY14, clock))
    probe.note(2026)
    routes = mo_routes(MAY14)
    client = RecordingReplay(routes)
    assert probe(client) is False
    assert probe(client) is False
    url = mo_ep.daily_actions_url(MAY14, 2026)
    client.routes[url] = Recorded(routes[url].body + b" ", "text/html")
    assert probe(client) is True


def test_mo_probe_sends_the_validators_it_holds() -> None:
    clock = Clock()
    probe = mo_live.DailyActionsProbe(now=Wall(NOON_MAY14, clock))
    probe.note(2026)
    url = mo_ep.daily_actions_url(MAY14, 2026)
    routes = mo_routes(MAY14)
    routes[url] = Recorded(routes[url].body, "text/html", etag='"d"')
    client = RecordingReplay(routes)
    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, url) == ('"d"', None)


# --- Missouri journals: the next House day and the Senate list ------------------------------------


def test_mo_journal_probe_reads_the_next_house_journal() -> None:
    probe = mo_journal.JournalsProbe()
    probe.note(2026, 46)
    client = RecordingReplay(mo_journal_routes())
    # The day 46 PDF is already posted at the current cursor: the first probe sees it as a
    # change, then the same bytes are quiet.
    assert probe(client) is True
    assert probe(client) is False
    # Day 47 is the House's error page (not posted): the missing state, not a change. A real
    # PDF posted there is one.
    probe.note(2026, 47)
    assert probe(client) is False
    url = mo_ep.house_journal_url(2026, 47)
    client.routes[url] = Recorded(moj_fixture("house-journal-046"), "application/pdf")
    assert probe(client) is True


def test_mo_journal_probe_sees_a_pdf_at_a_moved_house_day() -> None:
    probe = mo_journal.JournalsProbe()
    probe.note(2026, 47)
    url = mo_ep.house_journal_url(2026, 47)
    routes = mo_journal_routes()
    routes[url] = Recorded(moj_fixture("house-journal-046"), "application/pdf")
    assert probe(RecordingReplay(routes)) is True


def test_mo_journal_probe_sends_the_validators_it_holds() -> None:
    probe = mo_journal.JournalsProbe()
    probe.note(2026, 46)
    url = mo_ep.house_journal_url(2026, 46)
    routes = mo_journal_routes()
    routes[url] = Recorded(moj_fixture("house-journal-046"), "application/pdf", etag='"j"')
    client = RecordingReplay(routes)
    assert probe(client) is True  # the PDF at the moved cursor
    assert probe(client) is False
    assert second_sent(client, url) == ('"j"', None)


# --- Mississippi: each watched session's change list ----------------------------------------------


def test_ms_probe_reads_each_watched_listing() -> None:
    probe = ms.ListingsProbe()
    probe.note({"2026": "2026 Regular Session", "20261E": "2026 First Extraordinary Session"})
    routes = ms_routes()
    client = RecordingReplay(routes)
    assert probe(client) is False
    assert probe(client) is False  # both answer 304 to If-Modified-Since
    url = ms_listing("2026")
    client.routes[url] = Recorded(
        routes[url].body + b" ", "text/xml", last_modified="Wed, 23 Jun 2026 15:56:51 GMT"
    )
    assert probe(client) is True


def test_ms_probe_sends_only_last_modified_when_the_etag_rotates() -> None:
    probe = ms.ListingsProbe()
    probe.note({"2026": "2026 Regular Session", "20261E": "2026 First Extraordinary Session"})
    url = ms_listing("2026")
    routes = ms_routes()
    routes[url] = Recorded(
        routes[url].body, "text/xml", etag='"rotates-1"', last_modified=MS_LM["2026"]
    )
    client = RotatingEtag(routes, {url})
    assert probe(client) is False  # the start run's baseline
    assert probe(client) is False  # 304 from If-Modified-Since, not the rotating ETag
    assert second_sent(client, url) == (None, MS_LM["2026"])
    assert [status for sent, status in client.answers if sent == url] == [200, 304]


# --- no arguments is still one cron start ---------------------------------------------------------


FAST_MAIN_RUNNERS = (ky, la, md, me, mi, mn_actions, mo_live, ms)


@pytest.mark.parametrize("module", FAST_MAIN_RUNNERS)
def test_main_with_no_arguments_stays_one_run(module: Any, monkeypatch: Any) -> None:
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_main(argv: list[str], **kw: Any) -> int:
        calls.append((argv, kw))
        return 0

    monkeypatch.setattr(module.fast, "main", fake_main)
    assert module.main([]) == 0
    argv, kw = calls[0]
    assert argv == []  # no --hours: the old one-run path
    assert kw["probe"] is not None


class _Conn:
    def close(self) -> None:
        pass


def test_mn_votes_main_with_no_arguments_runs_once(monkeypatch: Any) -> None:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(mn_live, "run_votes", lambda *a, **k: calls.append((a, k)) or [])
    monkeypatch.setattr(mn_live, "connect", lambda url: _Conn())
    monkeypatch.setattr(mn_live, "PoliteClient", lambda agent: object())
    monkeypatch.setattr(mn_live, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(mn_live, "_store", lambda: object())
    assert mn_live.main([]) == 0
    assert len(calls) == 1 and calls[0][1] == {"with_hearings": True}


def test_mn_votes_main_polls_with_the_lists_probe(monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}

    def fake_serve(conn: Any, client: Any, store: Any, **kw: Any) -> dict[str, int]:
        seen.update(kw)
        return {"probes": 1, "changes": 0, "runs": 1}

    monkeypatch.setattr(mn_live.fast, "serve", fake_serve)
    monkeypatch.setattr(mn_live, "connect", lambda url: _Conn())
    monkeypatch.setattr(mn_live, "PoliteClient", lambda agent: object())
    monkeypatch.setattr(mn_live, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(mn_live, "_store", lambda: object())
    assert mn_live.main(["--hours", "1"]) == 0
    assert isinstance(seen["probe"], mn_live.ListsProbe)
    assert seen["seconds"] == 3600


def test_mn_votes_poll_run_hands_the_probe_the_session_keys(monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}
    runs: dict[str, Any] = {}

    def fake_serve(conn: Any, client: Any, store: Any, **kw: Any) -> dict[str, int]:
        seen.update(kw)
        return {"probes": 0, "changes": 0, "runs": 0}

    def fake_run_votes(conn: Any, client: Any, store: Any, **kw: Any) -> list[Any]:
        runs.update(kw)
        return []

    monkeypatch.setattr(mn_live.fast, "serve", fake_serve)
    monkeypatch.setattr(mn_live, "run_votes", fake_run_votes)
    monkeypatch.setattr(mn_live, "connect", lambda url: _Conn())
    monkeypatch.setattr(mn_live, "PoliteClient", lambda agent: object())
    monkeypatch.setattr(mn_live, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(mn_live, "_store", lambda: object())
    assert mn_live.main(["--hours", "1"]) == 0
    seen["run"](None, None, None)
    assert runs["note"] == seen["probe"].note
    assert runs["with_hearings"] is True


def test_mo_journal_main_without_hours_runs_once(monkeypatch: Any) -> None:
    calls: list[tuple[Any, ...]] = []
    result = SimpleNamespace(run_id=1, status="succeeded", counts={}, errors=[])
    monkeypatch.setattr(mo_journal, "run_live", lambda *a, **k: calls.append((a, k)) or result)
    monkeypatch.setattr(mo_journal, "connect", lambda url: _Conn())
    monkeypatch.setattr(mo_journal, "PoliteClient", lambda agent: object())
    monkeypatch.setattr(mo_journal, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(mo_journal.fast, "raw_store", lambda: object())
    assert mo_journal.main(["votes"]) == 0
    assert len(calls) == 1 and calls[0][1] == {}


def test_mo_journal_main_polls_the_votes_command(monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}

    def fake_serve(conn: Any, client: Any, store: Any, **kw: Any) -> dict[str, int]:
        seen.update(kw)
        return {"probes": 1, "changes": 0, "runs": 1}

    monkeypatch.setattr(mo_journal.fast, "serve", fake_serve)
    monkeypatch.setattr(mo_journal, "connect", lambda url: _Conn())
    monkeypatch.setattr(mo_journal, "PoliteClient", lambda agent: object())
    monkeypatch.setattr(mo_journal, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(mo_journal.fast, "raw_store", lambda: object())
    assert mo_journal.main(["votes", "--hours", "1"]) == 0
    assert isinstance(seen["probe"], mo_journal.JournalsProbe)
    assert seen["seconds"] == 3600
