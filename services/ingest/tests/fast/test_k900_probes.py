"""Replay the change checks without contacting any legislature."""

from pathlib import Path

from kestrel_ingest.http import Response

FIX = Path(__file__).parents[1] / "fixtures"


def response(body: bytes, stamp: str | None = None) -> Response:
    return Response("fixture", 200, None, body, None, stamp)


def test_new_york_compares_the_feed_without_its_window() -> None:
    from kestrel_ingest.adapters.ny_nysenate.live import feed_fingerprint

    shape = FIX / "ny_nysenate/shape"
    quiet = (shape / "updates-quiet.json").read_bytes()
    assert feed_fingerprint(quiet) == ""
    body = (shape / "updates-s1234.json").read_bytes()
    moved = body.replace(b'"toDateTime": "', b'"toDateTime": "2026-12-19')
    assert moved != body
    assert feed_fingerprint(body) == feed_fingerprint(moved)
    assert feed_fingerprint(body) != feed_fingerprint(body.replace(b"S1234", b"S1235"))


def test_massachusetts_calendar_ignores_only_its_verification_tokens() -> None:
    import gzip
    import re

    from kestrel_ingest.adapters.ma_malegislature.bills_live import calendar_digest

    page = gzip.decompress((FIX / "ma_malegislature_bills/194/calendar-House.html.gz").read_bytes())
    token = re.compile(rb'(name="__RequestVerificationToken" type="hidden" value=")[^"]*"')
    assert token.search(page)
    other = token.sub(rb'\1CfDJ8-another-request-token"', page)
    assert other != page
    assert calendar_digest(other) == calendar_digest(page)
    moved = page.replace(b"</body>", b"<p>H 9999</p></body>", 1)
    assert moved != page and calendar_digest(moved) != calendar_digest(page)


def test_the_massachusetts_probe_runs_on_a_real_change_only() -> None:
    import gzip

    from kestrel_ingest.adapters.ma_malegislature.bills import CALENDAR_URL
    from kestrel_ingest.adapters.ma_malegislature.bills_live import CalendarProbe

    from fast.kit import Recorded, ReplayHttp

    # Two fetches of the House calendar three seconds apart on 2026-12-19: only the
    # __RequestVerificationToken values differ.
    first, second = (
        gzip.decompress(
            (FIX / f"ma_malegislature_bills/k900/calendar-House-{n}.html.gz").read_bytes()
        )
        for n in ("a", "b")
    )
    assert first != second
    url = CALENDAR_URL["House"]
    client = ReplayHttp({url: Recorded(first, "text/html")})
    probe = CalendarProbe()
    assert probe(client) is False  # the first sight is the baseline
    client.routes[url] = Recorded(second, "text/html")
    assert probe(client) is False  # only the per-request tokens moved
    changed = second.replace(b"</body>", b"<p>H 9999</p></body>", 1)
    client.routes[url] = Recorded(changed, "text/html")
    assert probe(client) is True
    assert probe(client) is False


def test_massachusetts_bills_polls_its_calendar_with_start_to_start_sweeps(monkeypatch) -> None:
    from kestrel_ingest.adapters.ma_malegislature import bills_live
    from kestrel_ingest.fast import live as fast

    seen: dict[str, object] = {}
    monkeypatch.setattr(fast, "main", lambda argv, **kw: seen.update(kw) or 0)
    assert bills_live.main(["--hours", "1", "--every", "30"]) == 0
    assert isinstance(seen["probe"], bills_live.CalendarProbe)
    assert seen["sweep_from_start"] is True and seen["jurisdiction_id"] == bills_live.MA
