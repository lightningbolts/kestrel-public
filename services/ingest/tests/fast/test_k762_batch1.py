"""K-762 batch 1 (decision 0726): one cheap probe per fast adapter, and the old cron start.

Every answer is a recorded fixture (rule 14) or a hand-built 304; the clock is fake, so no test
sleeps or reaches a live source. For each runner with a probe the checks are the brief's:

* an unchanged source makes the probe return False (a 304, or the same items under a new
  per-request token);
* a changed source returns True;
* the second call sends the validators the first answer gave it;
* `main([])` with no arguments takes the old one-run path.

Arkansas's roll call runner (`ar_arkleg.live`) has no probe: its first request is a per-bill page
chosen from core, not a source-wide change list, so it stays on cron.
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.ak_basis import basis
from kestrel_ingest.adapters.ak_basis import live as ak
from kestrel_ingest.adapters.ak_basis.parse import AK, legislature
from kestrel_ingest.adapters.ar_arkleg import bills_live as ar_bills
from kestrel_ingest.adapters.ar_arkleg import live as ar_votes
from kestrel_ingest.adapters.ar_arkleg.bills import AR, recent_url
from kestrel_ingest.adapters.co_leg import live as co
from kestrel_ingest.adapters.co_leg.parse import CO, search_url
from kestrel_ingest.adapters.dc_lims import hearings as dc_hearings
from kestrel_ingest.adapters.dc_lims import live as dc
from kestrel_ingest.adapters.de_legis import live as de
from kestrel_ingest.adapters.de_legis import parse as de_parse
from kestrel_ingest.adapters.ia_legis import live as ia
from kestrel_ingest.adapters.ia_legis.parse import IA, general_assembly, session_daily_url
from kestrel_ingest.adapters.il_ilga import live as il
from kestrel_ingest.adapters.il_ilga import parse as il_parse
from kestrel_ingest.adapters.il_ilga.parse import IL
from kestrel_ingest.adapters.ks_kslegislature import live as ks
from kestrel_ingest.adapters.ks_kslegislature import parse as ks_parse
from kestrel_ingest.adapters.ks_kslegislature.parse import KS
from kestrel_ingest.http import Response

from fast.kit import Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CO_DIR = FIXTURES / "co_leg"
IL_DIR = FIXTURES / "il_ilga"

AK_NOW = datetime(2026, 8, 9, 0, 0, tzinfo=UTC)  # 4 PM August 8 in Juneau
AR_NOW = datetime(2025, 2, 12, 12, 0, tzinfo=UTC)  # 6 AM February 12 in Little Rock
CO_NOW = datetime(2026, 11, 26, 19, 0, tzinfo=UTC)  # noon November 26 in Denver
DC_NOW = datetime(2025, 2, 1, 17, 0, tzinfo=UTC)  # noon February 1 in Washington
DE_NOW = datetime(2026, 1, 13, 1, 0, tzinfo=UTC)  # 8 PM January 12 in Dover
IA_NOW = datetime(2026, 10, 2, 23, 0, tzinfo=UTC)  # 6 PM October 2 in Des Moines
IL_NOW = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)  # 9 AM November 24 in Springfield
KS_NOW = datetime(2026, 5, 5, 16, 0, tzinfo=UTC)  # 11 AM May 5 in Topeka

CO_MANIFEST: dict[str, str] = json.loads((CO_DIR / "manifest.json").read_text())
IL_MANIFEST: dict[str, Any] = json.loads((IL_DIR / "manifest.json").read_text())
CO_SEARCH = search_url(["2026 Regular Session"], 1, (("measures[]", "Memorial"),))


def gz(*parts: str) -> bytes:
    return gzip.decompress(FIXTURES.joinpath(*parts).read_bytes())


def co_body(url: str) -> bytes:
    return gzip.decompress((CO_DIR / CO_MANIFEST[url]).read_bytes())


def il_body(name: str) -> bytes:
    return gzip.decompress((IL_DIR / f"{name}.gz").read_bytes())


def il_recorded(name: str, *, as_url: str) -> tuple[str, Recorded]:
    entry = IL_MANIFEST[name]
    return as_url, Recorded(
        il_body(name),
        str(entry["media_type"] or "application/octet-stream"),
        entry["etag"],
        entry["last_modified"],
    )


class RecordingReplay(ReplayHttp):
    """A replay client that records the validators (and BASIS headers) every call sent."""

    def __init__(self, routes: dict[str, Recorded]) -> None:
        super().__init__(routes)
        self.sent: list[tuple[str, str | None, str | None, dict[str, str]]] = []

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        headers: dict[str, str] | None = None,
        **kw: Any,
    ) -> Response:
        self.sent.append((url, etag, last_modified, dict(headers or {})))
        return super().get(url, etag=etag, last_modified=last_modified, headers=headers, **kw)


def second_call(
    client: RecordingReplay, url: str
) -> tuple[str, str | None, str | None, dict[str, str]]:
    calls = [one for one in client.sent if one[0] == url]
    assert len(calls) >= 2, calls
    return calls[1]


def new_token(body: bytes, pattern: bytes) -> bytes:
    """The same page with a different per-request form token."""
    changed, found = re.subn(pattern, rb"\1changed", body, count=1)
    assert found == 1
    return changed


# --- the probes ----------------------------------------------------------------------------------


def test_the_alaska_probe_watches_its_change_list() -> None:
    today = date(2026, 8, 8)  # Juneau's day for AK_NOW
    since = today - ak.LOOKBACK
    url = basis.bills_url(legislature(today))
    body = gz("ak_basis", "changes-2026-08-01.json.gz")
    probe = ak.ChangesProbe(now=lambda: AK_NOW)
    client = RecordingReplay({url: Recorded(body, "application/json", etag='"ak"')})

    assert probe(client) is False  # the start run just read it: a baseline
    assert probe(client) is False  # a 304
    _, etag, _, headers = second_call(client, url)
    assert etag == '"ak"'
    assert headers[basis.QUERY_HEADER] == f"Actions;startdate={since.isoformat()}"
    assert headers[basis.VERSION_HEADER] == basis.VERSION

    client.routes[url] = Recorded(body + b"\n", "application/json", etag='"ak2"')
    assert probe(client) is True


def test_the_alaska_probe_compares_bodies_without_validators() -> None:
    """Production gets no ETag or Last-Modified from BASIS: "unchanged" is a 200 with the same
    bytes, which `SourceProbe`'s SHA-256, not a 304, must recognise."""
    today = date(2026, 8, 8)
    url = basis.bills_url(legislature(today))
    body = gz("ak_basis", "changes-2026-08-01.json.gz")
    probe = ak.ChangesProbe(now=lambda: AK_NOW)
    client = RecordingReplay({url: Recorded(body, "application/json")})

    assert probe(client) is False  # baseline
    assert probe(client) is False  # the same bytes again, served as a 200
    client.routes[url] = Recorded(body + b"\n", "application/json")
    assert probe(client) is True


def test_the_arkansas_bills_probe_ignores_the_form_token() -> None:
    today = date(2025, 2, 12)
    url = recent_url(today)
    body = gz("ar_arkleg_bills", "recent-2025-02-12.html.gz")
    probe = ar_bills.RecentProbe(now=lambda: AR_NOW)
    client = RecordingReplay({url: Recorded(body, "text/html", etag='"ar"')})

    assert probe(client) is False  # baseline
    assert probe(client) is False  # a 304
    assert second_call(client, url)[1] == '"ar"'

    token_only = new_token(body, rb'(name="__RequestVerificationToken" type="hidden" value=")[^"]*')
    client.routes[url] = Recorded(token_only, "text/html", etag='"ar2"')
    assert probe(client) is False  # a new token on the same items

    client.routes[url] = Recorded(body + b"\n", "text/html", etag='"ar3"')
    assert probe(client) is True


def test_the_colorado_probe_watches_the_search_without_its_token() -> None:
    discovery = search_url([], 1)
    watched = search_url(["2026 Regular Session"], 1)
    page = co_body(CO_SEARCH)
    probe = co.SearchProbe(now=lambda: CO_NOW)
    client = RecordingReplay(
        {
            discovery: Recorded(page, "text/html"),
            watched: Recorded(page, "text/html", etag='"co"'),
        }
    )

    assert probe(client) is False  # the discovery, then the baseline
    assert probe(client) is False  # a 304
    assert watched in {url for url, *_ in client.sent}
    assert second_call(client, watched)[1] == '"co"'

    token_only = new_token(page, rb'(<meta name="csrf-token" content=")[^"]*')
    client.routes[watched] = Recorded(token_only, "text/html", etag='"co2"')
    assert probe(client) is False  # a new token on the same search

    client.routes[watched] = Recorded(page + b"\n", "text/html", etag='"co3"')
    assert probe(client) is True


def test_the_dc_probe_watches_the_events_window() -> None:
    today = date(2025, 2, 1)
    url = dc_hearings.events_url(today - dc_hearings.LIVE_BEHIND, today + dc_hearings.LIVE_AHEAD, 1)
    live = (FIXTURES / "dc_lims_hearings" / "events-live.json").read_bytes()
    march = (FIXTURES / "dc_lims_hearings" / "events-2025-03.json").read_bytes()
    probe = dc.EventsProbe(now=lambda: DC_NOW)
    client = RecordingReplay({url: Recorded(live, "application/json", etag='"dc"')})

    assert probe(client) is False  # baseline
    assert probe(client) is False  # a 304
    assert second_call(client, url)[1] == '"dc"'

    client.routes[url] = Recorded(march, "application/json", etag='"dc2"')
    assert probe(client) is True


def test_the_delaware_probe_watches_todays_daily_record() -> None:
    today = date(2026, 1, 12)
    url = de_parse.daily_url(today)
    jan12 = gz("de_legis", "legis-delaware-gov-DailyRecords-Detail-date-20260112-b4368c69.gz")
    jan13 = gz("de_legis", "legis-delaware-gov-DailyRecords-Detail-date-20260113-52835f1f.gz")
    probe = de.DailyRecordProbe(now=lambda: DE_NOW)
    client = RecordingReplay({url: Recorded(jan12, "text/html", etag='"de"')})

    assert probe(client) is False  # baseline
    assert probe(client) is False  # a 304
    assert second_call(client, url)[1] == '"de"'

    client.routes[url] = Recorded(jan13, "text/html", etag='"de2"')
    assert probe(client) is True


DE_FEEDS = {
    "IntroducedLegislation": "legis-delaware-gov-RSSFeeds-IntroducedLegislation-6b42900d.gz",
    "CommitteeLegislation": "legis-delaware-gov-RSSFeeds-CommitteeLegislation-8f568653.gz",
    "OutofCommitteeLegislation": (
        "legis-delaware-gov-RSSFeeds-OutofCommitteeLegislation-a6e71665.gz"
    ),
    "InLieuLegislation": "legis-delaware-gov-RSSFeeds-InLieuLegislation-e2376440.gz",
    "StrickenLegislation": "legis-delaware-gov-RSSFeeds-StrickenLegislation-d1899b6f.gz",
    "HousePassedLegislation": "legis-delaware-gov-RSSFeeds-HousePassedLegislation-50e0fa4a.gz",
    "SenatePassedLegislation": "legis-delaware-gov-RSSFeeds-SenatePassedLegislation-c233a54c.gz",
    "GovernorSignedLegislation": (
        "legis-delaware-gov-RSSFeeds-GovernorSignedLegislation-2aa3f2fd.gz"
    ),
}


def test_the_delaware_probe_watches_the_feeds_a_run_reads() -> None:
    """The run reads the eight stage feeds first, so a feed-only change must fire within one
    probe while the Daily Record still answers 304."""
    today = date(2026, 1, 12)
    daily = de_parse.daily_url(today)
    jan12 = gz("de_legis", "legis-delaware-gov-DailyRecords-Detail-date-20260112-b4368c69.gz")
    feeds = {
        f"https://legis.delaware.gov/RSSFeeds/{name}": gz("de_legis", filename)
        for name, filename in DE_FEEDS.items()
    }
    probe = de.DailyRecordProbe(now=lambda: DE_NOW)
    probe.note(list(feeds))
    client = RecordingReplay(
        {daily: Recorded(jan12, "text/html", etag='"de"')}
        | {url: Recorded(body, "application/rss+xml") for url, body in feeds.items()}
    )

    assert probe(client) is False  # baseline daily and every feed
    assert set(feeds) <= {url for url, *_ in client.sent}

    # A feed's lastBuildDate alone moves: the items are the same, so it is not a change.
    feed = "https://legis.delaware.gov/RSSFeeds/HousePassedLegislation"
    quiet = re.sub(
        rb"<lastBuildDate>.*?</lastBuildDate>",
        b"<lastBuildDate>Sat, 01 Jan 2028 00:00:00 -0500</lastBuildDate>",
        feeds[feed],
        count=1,
    )
    client.routes[feed] = Recorded(quiet, "application/rss+xml")
    assert probe(client) is False

    # A new item on one feed is a change even though the Daily Record answered 304.
    item = (
        b"<item><title>HB 999</title><link>https://legis.delaware.gov/BillDetail/999</link></item>"
    )
    client.routes[feed] = Recorded(
        quiet.replace(b"</channel>", item + b"</channel>"), "application/rss+xml"
    )
    assert probe(client) is True


def test_the_iowa_probe_watches_session_daily() -> None:
    today = date(2026, 10, 2)
    url = session_daily_url(today, general_assembly(today))
    oct2 = gz("ia_legis", "daily-20261002.html.gz")
    oct1 = gz("ia_legis", "daily-20261001.html.gz")
    probe = ia.SessionDailyProbe(now=lambda: IA_NOW)
    client = RecordingReplay({url: Recorded(oct2, "text/html", etag='"ia"')})

    assert probe(client) is False  # baseline
    assert probe(client) is False  # a 304
    assert second_call(client, url)[1] == '"ia"'

    client.routes[url] = Recorded(oct1, "text/html", etag='"ia2"')
    assert probe(client) is True


def test_the_illinois_probe_watches_the_reports_a_run_reads() -> None:
    today = date(2026, 11, 24)  # a Tuesday: the run polls Tuesday and Monday
    assert [d.weekday() for d in il.report_days(today)] == [1, 0]
    routes = dict(
        [
            il_recorded("report-Tuesday.pdf", as_url=il_parse.report_url("Tuesday")),
            il_recorded("report-Monday.pdf", as_url=il_parse.report_url("Monday")),
        ]
    )
    tuesday = il_parse.report_url("Tuesday")
    probe = il.ReportProbe(now=lambda: IL_NOW)
    client = RecordingReplay(routes)

    assert probe(client) is False  # baseline
    assert probe(client) is False  # both answer 304
    assert second_call(client, tuesday)[1] == IL_MANIFEST["report-Tuesday.pdf"]["etag"]

    routes[tuesday] = il_recorded("report-Thursday.pdf", as_url=tuesday)[1]
    assert probe(client) is True


def test_the_kansas_probe_watches_the_events_list() -> None:
    today = date(2026, 5, 5)
    biennium = ks_parse.biennium_of(today)
    url = ks_parse.events_url(biennium)
    votes_url = ks_parse.votes_url(biennium)
    after = gz("ks_kslegislature", "events-0.json.gz")
    votes = gz("ks_kslegislature", "votes-0.json.gz")
    before = json.loads(after)
    before["results"] = before["results"][1:]
    probe = ks.EventsProbe(now=lambda: KS_NOW)
    client = RecordingReplay(
        {
            url: Recorded(json.dumps(before).encode(), "application/json", etag='"ks"'),
            votes_url: Recorded(votes, "application/json", etag='"ksv"'),
        }
    )

    assert probe(client) is False  # baseline
    assert probe(client) is False  # a 304
    assert second_call(client, url)[1] == '"ks"'

    client.routes[url] = Recorded(after, "application/json", etag='"ks2"')
    assert probe(client) is True


def test_the_kansas_probe_sees_a_roll_call_with_no_event() -> None:
    """A roll call can arrive without an event row. The events page repeats its bytes and the
    probe must still fire from the votes page, using the SHA-256 path production takes (no
    validators)."""
    today = date(2026, 5, 5)
    biennium = ks_parse.biennium_of(today)
    events_url = ks_parse.events_url(biennium)
    votes_url = ks_parse.votes_url(biennium)
    events = gz("ks_kslegislature", "events-0.json.gz")
    votes = gz("ks_kslegislature", "votes-0.json.gz")
    later = json.loads(votes)
    row = dict(later["results"][0])
    row["apn"] = (
        "b2025_26/year2/house/legislative_days/day055_20260505/vote_records/0001_HB0001.odt"
    )
    later["results"] = [row, *later["results"]]
    later["count"] += 1
    probe = ks.EventsProbe(now=lambda: KS_NOW)
    client = RecordingReplay(
        {
            events_url: Recorded(events, "application/json"),
            votes_url: Recorded(votes, "application/json"),
        }
    )

    assert probe(client) is False  # baseline
    assert probe(client) is False  # both bodies repeat, as the API serves them (no validators)
    client.routes[votes_url] = Recorded(json.dumps(later).encode(), "application/json")
    assert probe(client) is True  # a new roll call, though the events page did not move


# --- the command line ----------------------------------------------------------------------------

# (module, the attributes its `run` reads at call time, extra attributes to keep it offline,
# its jurisdiction)
RUNNERS: tuple[tuple[Any, tuple[str, ...], dict[str, Any], str], ...] = (
    (ak, ("_run_live",), {}, AK),
    (ar_bills, ("run_bills",), {}, AR),
    (co, ("_run_live",), {}, CO),
    (dc, ("run",), {}, dc_hearings.JURISDICTION),
    (de, ("_run_live",), {}, de_parse.DE),
    (ia, ("run_all",), {}, IA),
    (
        il,
        ("run_live",),
        {"_with_hearings": lambda conn, client, store, result: result},
        IL,
    ),
    (ks, ("run_live",), {}, KS),
)


@pytest.mark.parametrize(("module", "run_names", "extra", "jurisdiction"), RUNNERS)
def test_each_main_passes_a_probe_and_its_jurisdiction(
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
    run_names: tuple[str, ...],
    extra: dict[str, Any],
    jurisdiction: str,
) -> None:
    seen: dict[str, Any] = {}

    def fake_main(argv: list[str], **kw: Any) -> int:
        seen["argv"] = argv
        seen.update(kw)
        return 0

    monkeypatch.setattr(module.fast, "main", fake_main)
    assert module.main(["--hours", "1"]) == 0
    assert seen["argv"] == ["--hours", "1"]
    assert seen["probe"] is not None
    assert seen["jurisdiction_id"] == jurisdiction
    assert seen["timezone"]


@pytest.mark.parametrize(("module", "run_names", "extra", "jurisdiction"), RUNNERS)
def test_each_main_with_no_arguments_is_one_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    module: Any,
    run_names: tuple[str, ...],
    extra: dict[str, Any],
    jurisdiction: str,
) -> None:
    monkeypatch.setenv("KESTREL_BOT_DOMAIN", "example.test")
    monkeypatch.setenv("SCRAPER_CONTACT_EMAIL", "bot@example.test")
    monkeypatch.setenv("KESTREL_RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.delenv("R2_ACCOUNT_ID", raising=False)
    calls: list[int] = []

    def stub(*args: Any, **kw: Any) -> None:
        calls.append(1)
        return None

    for name in run_names:
        monkeypatch.setattr(module, name, stub)
    for name, value in extra.items():
        monkeypatch.setattr(module, name, value)

    def no_serve(*args: Any, **kw: Any) -> None:
        raise AssertionError("serve() ran without --hours")

    monkeypatch.setattr(module.fast, "serve", no_serve)
    assert module.main([]) == 0
    assert calls == [1]  # one cron start, not the poll loop


def test_arkansas_votes_stays_on_cron(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    assert ar_votes.main(["--hours", "1"]) == 2
    assert "usage: python -m kestrel_ingest.adapters.ar_arkleg.live" in capsys.readouterr().err


def test_arkansas_votes_main_with_no_arguments_is_one_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("KESTREL_BOT_DOMAIN", "example.test")
    monkeypatch.setenv("SCRAPER_CONTACT_EMAIL", "bot@example.test")
    calls: list[int] = []

    class FakeConn:
        def close(self) -> None:
            pass

    monkeypatch.setattr(ar_votes, "connect", lambda url: FakeConn())
    monkeypatch.setattr(ar_votes, "_store", lambda: None)
    monkeypatch.setattr(ar_votes, "run_votes", lambda *a, **k: calls.append(1) or [])
    monkeypatch.setattr(ar_votes.hearings, "run_hearings_live", lambda *a, **k: None)

    assert ar_votes.main([]) == 0
    assert calls == [1]
