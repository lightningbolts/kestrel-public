"""K-762 batch 4 (decision 0726): probes for the next set of fast adapters.

No real sleeping and no live request: every source answer comes from a fixture recorded once
(rule 14), and each probe's clock is a fixed callable. For every runner that gets a probe the
tests check the brief's four points:

* an unchanged source answers False, whether with a 304, with the same bytes under a moved ETag,
  or with the same bytes and no validators at all;
* a changed source answers True;
* the probe sends the validators it held on the second call;
* `main([])` still takes the old one-run path (it passes no `--hours` to `fast.main`).

Rhode Island's probe watches the two session-day lists, today's two day pages (a card added to a
day already listed changes only that page) and the two text indexes.

These runners get no probe, with the reason next to each `main`:

* South Carolina: its first request is a one- to two-megabyte status activity report with no
  validators.
* Utah: the hourly `billlist.jsp` is not the run's change source, and a 15-second probe would
  take two-thirds of its 10-second Crawl-delay slots.
* Virginia: under `fast.serve` every run blocks on the hub for 55 minutes, so the probe never
  runs in the window that matters; the runner is push-based and fills CSV gaps itself.
* Vermont milestones: two lists cost 60 seconds at the host's 30-second Crawl-delay, and
  back-to-back probes would starve the roll call runner on the same host.
* Vermont roll calls: no change list, and the 30-second Crawl-delay leaves no room for a
  15-second probe.
"""

from __future__ import annotations

import gzip
import importlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.ri_rilegislature import live as ri
from kestrel_ingest.adapters.ri_rilegislature.urls import (
    day_url as ri_day_url,
)
from kestrel_ingest.adapters.ri_rilegislature.urls import (
    list_url as ri_list_url,
)
from kestrel_ingest.adapters.ri_rilegislature.urls import (
    text_index_url as ri_text_url,
)
from kestrel_ingest.adapters.us_senate_press import live as press
from kestrel_ingest.adapters.us_senate_press.parse import LIST_URL as PRESS_URL
from kestrel_ingest.adapters.wa_wslws import endpoints as wa_endpoints
from kestrel_ingest.adapters.wa_wslws import live as wa
from kestrel_ingest.adapters.wa_wslws.replay import BIENNIUM as WA_BIENNIUM
from kestrel_ingest.adapters.wi_legis import live as wi
from kestrel_ingest.adapters.wi_legis import parse as wi_parse
from kestrel_ingest.adapters.wv_wvlegis import hearings as wv_hearings
from kestrel_ingest.adapters.wv_wvlegis import live as wv
from kestrel_ingest.adapters.wy_wyoleg import endpoints as wy_endpoints
from kestrel_ingest.adapters.wy_wyoleg import live as wy
from kestrel_ingest.fast import live as fast
from test_k516_wv_hearings import body as wv_body
from test_k516_wv_hearings import routes as wv_routes
from wa_wslws.test_wa_live import DAY as WA_DAY
from wa_wslws.test_wa_live import FEEDS as WA_FEEDS
from wa_wslws.test_wa_live import at as wa_at
from wa_wslws.test_wa_live import read as wa_read

from fast import sc_fixtures as sc
from fast import wi_fixtures as wi_fixtures
from fast.kit import Recorded, ReplayHttp
from fast.test_k137_wy_wyoleg_db import T0 as WY_T0
from fast.test_k137_wy_wyoleg_db import T1 as WY_T1
from fast.test_k137_wy_wyoleg_db import list_body as wy_list_body
from fast.test_k151_senate_press_db import PRESS as PRESS_FIXTURES
from fast.test_k151_senate_press_db import post_json
from fast.test_k153_ri_db import ETAGS as RI_ETAGS
from fast.test_k153_ri_db import MID_SITTING as RI_MID_SITTING
from fast.test_k153_ri_db import body as ri_body
from fast.test_k153_ri_db import cut_day as ri_cut_day
from fast.test_k153_ri_db import cut_list as ri_cut_list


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
    """The validators on the second request for `url` (the first is the baseline)."""
    calls = [one for one in client.sent if one[0] == url]
    assert len(calls) >= 2, calls
    return calls[1][1], calls[1][2]


# --- Rhode Island ---------------------------------------------------------------------------------


def ri_routes(now: datetime) -> dict[str, Recorded]:
    today = fast.local_today(now, ri.TZ)
    return {
        ri_list_url("House"): Recorded(ri_cut_list("House"), "text/html"),
        ri_list_url("Senate"): Recorded(ri_cut_list("Senate"), "text/html"),
        ri_day_url("House", today): Recorded(ri_body("day-House-20260303"), "text/html"),
        ri_day_url("Senate", today): Recorded(ri_body("day-Senate-20260414"), "text/html"),
        ri_text_url("House", 2026): Recorded(
            ri_body("text-House-2026"), "text/html", *RI_ETAGS["House"]
        ),
        ri_text_url("Senate", 2026): Recorded(
            ri_body("text-Senate-2026"), "text/html", *RI_ETAGS["Senate"]
        ),
    }


def test_ri_probe_is_quiet_until_a_list_or_index_changes() -> None:
    now = datetime(2026, 11, 27, 17, 0, tzinfo=UTC)
    probe = ri.VoteProbe(now=lambda: now)
    routes = ri_routes(now)
    client = RecordingReplay(routes)

    assert probe(client) is False  # the start run's baseline
    assert probe(client) is False  # the indexes answer 304, the lists the same bytes
    assert second_sent(client, ri_text_url("House", 2026)) == RI_ETAGS["House"]

    # A moved ETag on the same bytes is not a change.
    routes[ri_text_url("House", 2026)] = Recorded(
        ri_body("text-House-2026"), "text/html", '"moved"'
    )
    assert probe(client) is False

    # The House day list gained a session day: no validators, so its SHA-256 is the change.
    routes[ri_list_url("House")] = Recorded(ri_cut_list("House") + b"\n", "text/html")
    assert probe(client) is True


def test_ri_probe_sees_a_card_added_to_todays_day_page() -> None:
    now = RI_MID_SITTING  # 4:20 PM Eastern on a sitting day
    probe = ri.VoteProbe(now=lambda: now)
    senate = ri_day_url("Senate", fast.local_today(now, ri.TZ))
    routes = ri_routes(now)
    routes[senate] = Recorded(ri_cut_day("Senate", "20260414", 5), "text/html")
    client = RecordingReplay(routes)

    assert probe(client) is False  # baseline: five cards on today's Senate page
    assert probe(client) is False

    # The sixth card is added to today's already-listed day (K-153 MID_SITTING): only that
    # page changes, so the probe must watch it as well as the day list.
    client.routes[senate] = Recorded(ri_body("day-Senate-20260414"), "text/html")
    assert probe(client) is True


def test_ri_probe_treats_an_unposted_day_as_missing() -> None:
    now = RI_MID_SITTING
    probe = ri.VoteProbe(now=lambda: now)
    house = ri_day_url("House", fast.local_today(now, ri.TZ))
    routes = ri_routes(now)
    routes[house] = Recorded(b"no such day", "text/html")  # a 200 page, not a day page
    client = RecordingReplay(routes)

    assert probe(client) is False  # the missing state is the baseline
    assert probe(client) is False  # still missing: its changing bytes are not a change

    # The day is posted: the first real page is a change.
    client.routes[house] = Recorded(ri_body("day-House-20260303"), "text/html")
    assert probe(client) is True


# --- runners with no probe ------------------------------------------------------------------------
# South Carolina, Utah, Virginia and Vermont's milestones stay on cron. Their reasons are next to
# each `main`; the VT roll call runner was never given a probe either.


def test_sc_report_is_over_the_size_line() -> None:
    # The live report the run reads is every bill that moved, not just the fixture bills: the
    # recorded two-day House report is over the brief's 1 MB line, with no validators.
    assert len(sc.raw("report-H-05-05-2026-05-07-2026.html")) > 1_000_000


# --- Washington -----------------------------------------------------------------------------------


def test_wa_probe_is_quiet_until_a_change_feed_changes() -> None:
    now = wa_at(WA_DAY, hour=20)
    probe = wa.FeedProbe(now=lambda: now)
    today = WA_DAY
    status = wa_endpoints.status_changes_by_date(WA_BIENNIUM, today, today)
    introduced = wa_endpoints.introduced_since(today)
    # The service sends no validators today; the probe still passes back any it is given.
    routes = {
        status: Recorded(wa_read(WA_FEEDS[status]), etag='"wa-status"'),
        introduced: Recorded(wa_read(WA_FEEDS[introduced])),
    }
    client = RecordingReplay(routes)

    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, status) == ('"wa-status"', None)

    # A status line entered for another bill changes the day's feed (a new ETag, as a changed
    # answer would carry).
    client.routes[status] = Recorded(
        wa_read("status-changes-2026-02-11-to-2026-02-12.xml"), etag='"wa-status-2"'
    )
    assert probe(client) is True


# --- Wisconsin ------------------------------------------------------------------------------------


def test_wi_probe_is_quiet_until_a_vote_list_changes() -> None:
    now = datetime(2026, 2, 20, 5, 30, tzinfo=UTC)  # 11:30 PM Central on February 19
    probe = wi.VoteListProbe(now=lambda: now)
    assembly = wi_parse.vote_list_url(wi_fixtures.YEAR, "assembly")
    senate = wi_parse.vote_list_url(wi_fixtures.YEAR, "senate")
    routes = {
        assembly: Recorded(
            wi_fixtures.votes_until("assembly", wi_fixtures.LAST_VOTE_BEFORE["assembly"]).encode(),
            "text/html",
            '"wi-assembly"',
        ),
        senate: Recorded(
            wi_fixtures.votes_until("senate", wi_fixtures.LAST_VOTE_BEFORE["senate"]).encode(),
            "text/html",
        ),
    }
    client = RecordingReplay(routes)

    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, assembly) == ('"wi-assembly"', None)

    # Two new Assembly roll calls appear past the last number seen.
    client.routes[assembly] = Recorded(
        wi_fixtures.votes_until("assembly", wi_fixtures.LAST_VOTE["assembly"]).encode(),
        "text/html",
    )
    assert probe(client) is True


# --- West Virginia --------------------------------------------------------------------------------


def test_wv_probe_is_quiet_until_a_schedule_page_changes() -> None:
    now = datetime(2026, 12, 6, 21, 0, tzinfo=UTC)  # 4 PM in Charleston
    probe = wv.ScheduleProbe(now=lambda: now)
    routes = wv_routes(now)
    house = wv_hearings.HOUSE_RECENT
    routes[house] = Recorded(routes[house].body, "text/html", '"wv-house"')
    client = RecordingReplay(routes)

    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, house) == ('"wv-house"', None)

    # The House recent page gained a meeting.
    client.routes[house] = Recorded(wv_body("house-recent.html") + b"\n", "text/html")
    assert probe(client) is True


# --- Wyoming --------------------------------------------------------------------------------------


def test_wy_probe_is_quiet_until_the_change_list_changes() -> None:
    now = WY_T0.replace(tzinfo=ZoneInfo("America/Denver")).astimezone(UTC)
    probe = wy.ListProbe(now=lambda: now)
    since = WY_T0.date() - wy.LOOKBACK
    this_year = wy_endpoints.bill_list(WY_T0.year, since)
    last_year = wy_endpoints.bill_list(WY_T0.year - 1, since)
    routes = {
        this_year: Recorded(wy_list_body(WY_T0, since), etag='"wy-list"'),
        last_year: Recorded(b'{"value": []}'),
    }
    client = RecordingReplay(routes)

    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, this_year) == ('"wy-list"', None)

    # A bill got a newer last action.
    client.routes[this_year] = Recorded(wy_list_body(WY_T1, since))
    assert probe(client) is True


# --- Senate press gallery -------------------------------------------------------------------------


def test_us_senate_press_probe_is_quiet_until_the_list_changes() -> None:
    now = datetime(2026, 11, 20, 5, 0, tzinfo=UTC)
    probe = press.PostsProbe(now=lambda: now)
    body = gzip.decompress((PRESS_FIXTURES / "list.json.gz").read_bytes())
    routes = {PRESS_URL: Recorded(body, etag='"press"')}
    client = RecordingReplay(routes)

    assert probe(client) is False
    assert probe(client) is False
    assert second_sent(client, PRESS_URL) == ('"press"', None)

    # The gallery edited or added a post.
    client.routes[PRESS_URL] = Recorded(json.dumps([post_json("post-91402.json.gz")]).encode())
    assert probe(client) is True


# --- the old one-run path -------------------------------------------------------------------------

PROBED = (
    ("ri", ri),
    ("wa", wa),
    ("wi", wi),
    ("wv", wv),
    ("wy", wy),
    ("us-senate-press", press),
)

NO_PROBE = (
    ("sc", "kestrel_ingest.adapters.sc_statehouse.live"),
    ("ut", "kestrel_ingest.adapters.ut_legislature.live"),
    ("va", "kestrel_ingest.adapters.va_lis.live"),
    ("vt-milestones", "kestrel_ingest.adapters.vt_legislature.milestones"),
)


@pytest.mark.parametrize(("name", "module"), PROBED, ids=[name for name, _ in PROBED])
def test_main_without_arguments_is_still_one_cron_start(
    name: str, module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_main(argv: list[str], **kw: Any) -> int:
        seen["argv"] = argv
        seen.update(kw)
        return 0

    monkeypatch.setattr(fast, "main", fake_main)
    assert module.main([]) == 0
    assert seen["argv"] == []  # no --hours: the one-run path, not serve()
    assert seen["probe"] is not None
    assert seen["jurisdiction_id"]


@pytest.mark.parametrize(("name", "module"), NO_PROBE, ids=[name for name, _ in NO_PROBE])
def test_unprobed_runner_passes_no_probe(
    name: str, module: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = importlib.import_module(module)
    seen: dict[str, Any] = {}

    def fake_main(argv: list[str], **kw: Any) -> int:
        seen["argv"] = argv
        seen.update(kw)
        return 0

    monkeypatch.setattr(fast, "main", fake_main)
    assert mod.main([]) == 0
    assert seen["argv"] == []
    assert seen.get("probe") is None  # the runner behaves as today
    # The comment is in the source file, where the next reader of main will see it.
    assert "no poll probe" in Path(mod.__file__).read_text()


def test_the_vt_roll_call_runner_explains_itself() -> None:
    """It has no fast.main probe at all, so its source carries the reason."""
    from kestrel_ingest.adapters.vt_legislature import live as vt_live

    assert "no poll probe" in Path(vt_live.__file__).read_text()


def test_the_probe_interval_floor_is_unchanged() -> None:
    # Guard the default probe interval contract (10 s since decision 0783).
    assert fast.probe_args(["--hours", "1"]) == (1.0, 10.0)
    assert fast.probe_args([]) is None
