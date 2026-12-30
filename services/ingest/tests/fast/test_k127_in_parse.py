"""K-127 Indiana fast adapter: the parser and the keyed client (decision 0163).

The payloads are hand-written to the field names the Open States Indiana scraper reads (see the
fixtures' README): the key that every IGA API call needs exists only as a GitHub secret. No test
calls the API; the client tests use a fake opener.
"""

from __future__ import annotations

import io
import urllib.error
import urllib.request
from datetime import date
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.in_iga import endpoints, live
from kestrel_ingest.adapters.in_iga.parse import (
    IN,
    LOWER,
    UPPER,
    ShapeChanged,
    bill_key,
    bills_named,
    canonical,
    classify,
    listing_page,
    parse_bill,
    session_year,
    todays_items,
)
from kestrel_ingest.http import RobotsDisallowed
from kestrel_ingest.pipeline.stage import bill_state

SHAPE = Path(__file__).resolve().parents[1] / "fixtures" / "in_iga" / "shape"
TODAY = date(2027, 1, 14)


def body(name: str) -> bytes:
    return (SHAPE / name).read_bytes()


def bill(name: str, actions: str | None = None, today: date = TODAY) -> Any:
    snap = parse_bill(
        body(f"bill-2027-{name}.json"),
        [body(actions or f"actions-2027-{name}.json")],
        session="2027",
        today=today,
    )
    assert snap is not None
    return snap


# --- identity (rule 6) ----------------------------------------------------------------------------


def test_names_follow_open_states_and_the_site() -> None:
    assert canonical("HB1001") == "HB1001"
    assert canonical("SB0001") == "SB1"
    assert canonical("HC0001") == "HCR1"  # the API's concurrent resolution letters
    assert canonical("SJ0002") == "SJR2"
    assert canonical("SJR 2") == "SJR2"
    with pytest.raises(ShapeChanged):
        canonical("XB1")


def test_a_bill_is_its_year_type_and_number() -> None:
    key = bill_key("2027", "HB1001")
    assert (key.jurisdiction_id, key.session_identifier, key.chamber_id) == (IN, "2027", LOWER)
    assert (key.bill_type, key.base_number) == ("HB", 1001)
    # Indiana numbers each year: HB 1001 of 2027 and of 2028 are two bills.
    assert bill_key("2028", "HB1001") != key
    assert bill_key("2027", "SB0001").chamber_id == UPPER


def test_the_session_followed_turns_over_in_november() -> None:
    assert session_year(date(2027, 1, 14)) == "2027"
    assert session_year(date(2026, 10, 31)) == "2026"
    assert session_year(date(2026, 11, 26)) == "2027"  # Organization Day and prefiling


# --- listings and hints ---------------------------------------------------------------------------


def test_the_listing_pages() -> None:
    items, nxt = listing_page(body("listing-2027-1.json"))
    assert [n for n, _ in items] == ["HB1001", "HB1002", "SB1", "HCR1"]
    assert dict(items)["HCR1"] == "/2027/bills/hc0001"
    assert nxt == "/2027/bills?page=2&per_page=50"
    assert endpoints.next_page(nxt) == "https://api.iga.in.gov/2027/bills?page=2"
    assert listing_page(body("listing-2027-2.json"))[1] is None


def test_todays_meetings_and_their_agenda_bills() -> None:
    links, nxt = todays_items(body("meetings-2027.json"), TODAY)
    assert links == ["/2027/meetings/5101"] and nxt is None
    assert todays_items(body("meetings-2027.json"), date(2027, 1, 13))[0] == ["/2027/meetings/5090"]
    assert bills_named(body("meeting-2027-01-14.json")) == {"SB2", "HB1001"}
    assert bills_named(b'{"text": "HCR 4, SJR 2 and HB1001.03.COMH"}') == {"HCR4", "SJR2", "HB1001"}


# --- one bill -------------------------------------------------------------------------------------


def test_actions_classify_in_indianas_words() -> None:
    assert classify("Authored by Representative Example") == ("introduction",)
    assert classify("First reading: referred to Committee on Judiciary") == (
        "reading-1",
        "referral-committee",
    )
    assert classify("Committee report: amend do pass, adopted") == ("committee-passage-favorable",)
    assert classify("Committee report: do not pass, adopted") == ("committee-passage-unfavorable",)
    assert classify("Third reading: passed; Roll Call 12: yeas 45, nays 4") == (
        "reading-3",
        "passage",
    )
    assert classify("Third reading: failed; Roll Call 9: yeas 20, nays 29") == (
        "reading-3",
        "failure",
    )
    assert classify("Signed by the Governor") == ("executive-signature",)
    assert classify("Vetoed by the Governor") == ("executive-veto",)
    assert classify("Public Law 12") == ("became-law",)
    assert classify("Motion to concur filed") == ()


def test_a_bill_parses_into_one_snapshot() -> None:
    snap = bill("HB1001")
    assert snap.source == "in-iga" and snap.source_key == "2027/HB1001"
    assert snap.identifier == "HB 1001" and snap.session_identifier == "2027"
    assert snap.title == "Property tax relief."
    assert snap.description.startswith("Property tax relief. Provides a credit")
    assert snap.subjects == ("PROPERTY TAX", "TAXATION")
    assert snap.classification == ("bill",)
    assert snap.introduced_on == date(2027, 1, 8)
    assert [a.classification for a in snap.actions] == [
        ("introduction",),
        (),
        ("reading-1", "referral-committee"),
    ]
    assert snap.actions[2].committee_ref == "Ways and Means"
    assert {a.chamber_id for a in snap.actions} == {LOWER}
    assert [(s.name_raw, s.kind, s.chamber_id, s.source_member_id) for s in snap.sponsors] == [
        ("Ann Example", "primary", LOWER, "ann_example_1"),
        ("Ben Sample", "cosponsor", LOWER, "ben_sample_2"),
    ]
    (v,) = snap.versions
    assert v.source_version_key == "HB1001.01.INTR"
    assert v.version_date == date(2027, 1, 8)
    assert v.url == (
        "https://iga.in.gov/pdf-documents/125/2027/house/bills/HB1001/HB1001.01.INTR.pdf"
    )
    assert snap.votes == ()  # roll calls stay with Open States (decision 0163)
    assert bill_state(snap).stage == "in_committee"


def test_a_law_reaches_enacted_and_the_governor_has_no_chamber() -> None:
    snap = bill("SB1")
    signed = next(a for a in snap.actions if a.description == "Signed by the Governor")
    assert signed.chamber_id is None and signed.actor == "executive"
    assert snap.actions[-1].chamber_id == UPPER  # 'Public Law 12' names no governor
    assert bill_state(snap).stage == "enacted"
    # The second chamber's sponsor sits in the other house.
    assert [(s.name_raw, s.kind, s.chamber_id) for s in snap.sponsors] == [
        ("Cal Tester", "primary", UPPER),
        ("Dee Builder", "primary", LOWER),
    ]
    assert len(snap.versions) == 4


def test_a_concurrent_resolution_keeps_open_states_letters() -> None:
    snap = bill("HCR1")
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("HCR", 1, "HCR 1")
    assert snap.classification == ("concurrent resolution",)
    assert not snap.simple_resolution
    assert snap.versions[0].url.endswith("/house/resolutions/HC0001/HC0001.01.INTR.pdf")
    assert bill_state(snap).stage == "passed_origin"


def test_a_vehicle_bill_is_skipped() -> None:
    assert parse_bill(b"{}", [], session="2027", today=TODAY) is None


def test_a_changed_shape_fails_the_bill() -> None:
    with pytest.raises(ShapeChanged):
        parse_bill(b'{"billName": "HB1001"}', [], session="2027", today=TODAY)
    with pytest.raises(ShapeChanged):
        parse_bill(body("bill-2027-HB1001.json"), [b'{"actions": []}'], session="2027", today=TODAY)


def test_a_bill_dies_when_its_year_is_over() -> None:
    assert bill("SB2", today=date(2028, 1, 2)).session_ended
    assert bill_state(bill("SB2", today=date(2028, 1, 2))).stage == "dead"
    assert not bill("SB2").session_ended


# --- the key and the client (decisions 0045 and 0076) ---------------------------------------------


def test_the_key_comes_from_the_environment_or_the_key_file(tmp_path: Path) -> None:
    keys = tmp_path / "keys.env"
    keys.write_text("NEW_YORK_API_KEY=ny\nINDIANA_API_KEY= in-key \n")
    assert endpoints.api_key({"INDIANA_API_KEY": "env-key"}) == "env-key"
    assert endpoints.api_key({"OPENSTATES_KEYS_FILE": str(keys)}) == "in-key"
    assert endpoints.api_key({"OPENSTATES_KEYS_FILE": str(tmp_path / "none")}) is None


def test_no_key_skips_indiana(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any) -> None:
    monkeypatch.delenv("INDIANA_API_KEY", raising=False)
    monkeypatch.setenv("OPENSTATES_KEYS_FILE", str(tmp_path / "none"))
    assert live.main([]) == 0
    assert capsys.readouterr().out.strip() == "in-iga: skipped: no key (INDIANA_API_KEY)"


class _Resp(io.BytesIO):
    def __init__(self, status: int, data: bytes) -> None:
        super().__init__(data)
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = "application/json"


class FakeOpener:
    """Answers by path; records each request's URL and headers."""

    def __init__(self, answers: dict[str, tuple[int, bytes]]) -> None:
        self.answers = answers
        self.seen: list[tuple[str, dict[str, str]]] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> _Resp:
        self.seen.append((request.full_url, {k.lower(): v for k, v in request.header_items()}))
        status, data = self.answers[request.full_url]
        if status >= 400:
            headers = Message()
            headers["Content-Type"] = "application/json"
            raise urllib.error.HTTPError(request.full_url, status, "x", headers, io.BytesIO(data))
        return _Resp(status, data)


def client(answers: dict[str, tuple[int, bytes]]) -> tuple[endpoints.IgaHttp, FakeOpener]:
    opener = FakeOpener(answers)
    return endpoints.IgaHttp("Kestrel/test", "secret-key", min_interval=0, opener=opener), opener


def test_robots_txt_and_every_call_carry_the_key() -> None:
    url = "https://api.iga.in.gov/2027/bills"
    http, opener = client(
        {
            "https://api.iga.in.gov/robots.txt": (200, b"User-agent: *\nAllow: /\n"),
            url: (200, b"{}"),
        }
    )
    resp = http.get(url)
    assert resp.status == 200 and resp.url == url  # no key in the URL
    assert [u for u, _ in opener.seen] == ["https://api.iga.in.gov/robots.txt", url]
    for _, headers in opener.seen:
        assert headers["x-api-key"] == "secret-key"
        assert headers["accept"] == "application/json"
        assert headers["user-agent"] == "Kestrel/test"


def test_a_403_robots_txt_disallows_the_api() -> None:
    http, opener = client({"https://api.iga.in.gov/robots.txt": (403, b"Invalid API key")})
    with pytest.raises(RobotsDisallowed):
        http.get("https://api.iga.in.gov/2027/bills")
    assert len(opener.seen) == 1


def test_robots_txt_rules_are_obeyed() -> None:
    http, _ = client(
        {"https://api.iga.in.gov/robots.txt": (200, b"User-agent: *\nDisallow: /2027/meetings\n")}
    )
    with pytest.raises(RobotsDisallowed):
        http.get("https://api.iga.in.gov/2027/meetings")


def test_a_rejected_key_fails_loudly() -> None:
    url = "https://api.iga.in.gov/2027/bills"
    http, _ = client({"https://api.iga.in.gov/robots.txt": (404, b""), url: (401, b"{}")})
    with pytest.raises(endpoints.KeyRejected):
        http.get(url)


def test_a_redirect_is_never_followed_with_the_key() -> None:
    handler = endpoints._NoRedirect()
    request = urllib.request.Request("https://api.iga.in.gov/2027/rollcalls/1?format=pdf")
    with pytest.raises(endpoints.RedirectRefused, match="elsewhere.example"):
        handler.redirect_request(request, None, 302, "Found", {}, "http://elsewhere.example/x.pdf")


def test_the_key_goes_only_to_the_api_over_tls() -> None:
    http, _ = client({})
    with pytest.raises(ValueError):
        http._keyed_get("http://api.iga.in.gov/2027/bills")
    with pytest.raises(ValueError):
        http._keyed_get("https://iga.in.gov/pdf-documents/x.pdf")
