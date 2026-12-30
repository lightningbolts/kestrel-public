"""K-684: Indiana and Colorado read the newest published edition, not a year written in the code.

On 2026-12-09 the Indiana adapter still asked for the 2025 code, which the ALISON API lists as
empty, while the 2026 edition (37 titles) was out; Colorado's archive address named 2026 and
would have gone stale in 2027. No network: the API and index answers are stand-ins.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.in_iga import endpoints as iga
from kestrel_ingest.http import Response
from kestrel_ingest.statutes.states import FetchUnit, co, in_


def fixture(directory: str, name: str) -> bytes:
    return (Path(__file__).parent / "fixtures" / directory / name).read_bytes()


class _Api:
    def __init__(self, years: dict[int, list[str]], refuse: tuple[int, ...] = ()) -> None:
        self.years = years
        self.refuse = refuse
        self.asked: list[str] = []

    def get(self, url: str) -> Response:
        self.asked.append(url)
        year = int(url.split("/")[3])
        if year in self.refuse:
            raise iga.KeyRejected(url)
        items = [{"number": n, "name": f"TITLE {n}"} for n in self.years.get(year, [])]
        body = json.dumps({"itemCount": len(items), "items": items}).encode()
        return Response(url, 200, "application/json", body)


def test_indiana_takes_the_newest_year_the_api_lists() -> None:
    api = _Api({2026: [str(n) for n in range(1, 38)], 2023: ["1"]}, refuse=(2027,))
    found = in_.api_edition(api, today=date(2026, 12, 9))
    assert found is not None
    year, titles = found
    assert year == 2026
    assert titles[0] == "1" and titles[-1] == "37"
    assert api.asked[0] == "https://api.iga.in.gov/2027/ic/titles"


def test_indiana_skips_an_empty_year() -> None:
    api = _Api({2025: [], 2024: ["1", "2"]})
    assert in_.api_edition(api, today=date(2026, 1, 15)) == (2024, ("1", "2"))


def test_indiana_without_the_api_uses_the_calendar() -> None:
    assert in_.edition_year(date(2026, 12, 9)) == 2026
    assert in_.edition_year(date(2027, 3, 1)) == 2026
    assert in_.edition_year(date(2027, 7, 1)) == 2027


def test_indiana_plan_uses_the_api_edition(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(iga, "api_key", lambda env=None: "k")
    monkeypatch.setattr(in_, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(in_, "api_edition", lambda client, today=None: (2026, ("1", "37")))
    units = in_.CODE.plan(object())
    assert [u.url for u in units] == [
        "https://iga.in.gov/ic/2026/Title_1.html",
        "https://iga.in.gov/ic/2026/Title_37.html",
    ]
    assert dict(units[0].headers)["Referer"] == "https://iga.in.gov/laws/2026/ic/titles/1"


def test_indiana_parse_links_the_unit_year() -> None:
    unit = FetchUnit(url="https://iga.in.gov/ic/2026/Title_22.html", kind="title")
    parsed = in_.CODE.parse(unit, fixture("k662_in", "Title_22.html"))
    assert parsed.nodes
    assert all("/laws/2026/ic/titles/22#" in (n.official_url or "") for n in parsed.nodes)


class _Index:
    def __init__(self, page: bytes | None, fail: bool = False) -> None:
        self.page = page
        self.fail = fail
        self.client = None

    def get(self, url: str) -> Any:
        if self.fail:
            raise OSError("down")
        return self.page


def test_colorado_takes_the_newest_archive_the_index_links() -> None:
    page = (
        b'<a href="crs2024-htm.zip">2024</a><a href="crs2026-htm.zip">2026</a>'
        b'<a href="/crs/crs2027-htm.zip">2027</a><a href="crs2025-htm.zip">2025</a>'
    )
    assert co.CODE.plan(_Index(page))[0].url == "https://olls.info/crs/crs2027-htm.zip"


def test_colorado_falls_back_when_the_index_fails() -> None:
    assert co.CODE.plan(_Index(None, fail=True))[0].url == co.ZIP
    assert co.CODE.plan(_Index(b"<html>no links</html>"))[0].url == co.ZIP


def test_washington_session_is_the_current_biennium() -> None:
    from kestrel_ingest.statutes.__main__ import current_session

    assert current_session(date(2026, 12, 9)) == "2025-2026"
    assert current_session(date(2027, 1, 11)) == "2027-2028"
    assert current_session(date(2028, 6, 1)) == "2027-2028"
