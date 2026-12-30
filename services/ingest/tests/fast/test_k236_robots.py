"""K-236 robots.txt read by RFC 9309 (rule 12, decision 0314).

tests/fixtures/robots holds the robots.txt files of www.oklegislature.gov
(webserver1.lsb.state.ok.us serves the same bytes), leg.colorado.gov and sutra.oslpr.org, each
fetched once on 2026-11-28. Python's urllib.robotparser allows the paths these tests check are
disallowed. No test calls a live source (rule 14).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import types
import urllib.error
import urllib.robotparser
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest import http, robots
from kestrel_ingest.backfill import fetch as backfill_fetch
from kestrel_ingest.http import PoliteClient, RobotsDisallowed, RobotsUnavailable, crawl_delay

ROOT = Path(__file__).resolve().parents[4]
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "robots"
UA = "Kestrel/0.1 (+https://kestrel.joinclick.co/bot; bot@kestrel.joinclick.co)"


def fixture(host: str) -> str:
    return (FIXTURES / f"{host}.txt").read_bytes().decode("utf-8")


def rules(host: str) -> robots.RobotsTxt:
    return robots.parse(fixture(host))


def test_the_manifest_matches_the_recorded_files() -> None:
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    for name, entry in manifest.items():
        assert hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest() == entry["sha256"]


# --- the three files the standard library misread -------------------------------------------


def test_oklahoma_disallows_everything_for_kestrel() -> None:
    """`User-agent: *`, a blank line, then `Disallow: /`: the blank line ends nothing."""
    ok = rules("oklegislature.gov")
    for url in (
        "https://www.oklegislature.gov/cf_pdf/2025-26%20INT/hB/HB1001%20INT.PDF",
        "http://webserver1.lsb.state.ok.us/cf_pdf/2025-26%20INT/SB/SB1%20INT.PDF",
        "https://www.oklegislature.gov/BillInfo.aspx?Bill=HB1001&Session=2500",
        "https://www.oklegislature.gov/",
    ):
        assert not ok.can_fetch(UA, url), url
    # The longer Allow lines for static assets win over `Disallow: /`.
    assert ok.can_fetch(UA, "https://www.oklegislature.gov/sites/default/files/site.css")
    # Googlebot has its own group, which allows the pages but not the PDFs.
    assert ok.can_fetch("Googlebot/2.1", "https://www.oklegislature.gov/BillInfo.aspx")
    assert not ok.can_fetch("Googlebot/2.1", "https://www.oklegislature.gov/cf_pdf/a.pdf")
    # What the standard library made of the same file.
    old = urllib.robotparser.RobotFileParser()
    old.parse(fixture("oklegislature.gov").splitlines())
    assert old.can_fetch(UA, "https://www.oklegislature.gov/cf_pdf/x.pdf")


def test_colorado_disallows_the_file_downloads() -> None:
    co = rules("leg.colorado.gov")
    for url in (
        "https://leg.colorado.gov/bill_files/110632/download",
        "https://leg.colorado.gov/bill_amendments/5531/download",
        "https://leg.colorado.gov/committee_report_files/77/download",
        "https://leg.colorado.gov/laws/session-laws/2024/download",
        "https://leg.colorado.gov/house/journal",
    ):
        assert not co.can_fetch(UA, url), url
    for url in (
        "https://leg.colorado.gov/bills/hb24-1001",
        "https://leg.colorado.gov/bills/bill-search?page=2",
        "https://leg.colorado.gov/bill_votes/12345",
        "https://leg.colorado.gov/committee_meeting_hearing_items/1/votes/2",
        "https://leg.colorado.gov/bill_files/110632",  # the pattern needs '/download' after
    ):
        assert co.can_fetch(UA, url), url
    old = urllib.robotparser.RobotFileParser()
    old.parse(fixture("leg.colorado.gov").splitlines())
    assert old.can_fetch(UA, "https://leg.colorado.gov/bill_files/110632/download")


def test_puerto_rico_disallows_the_documents() -> None:
    """`Allow: /` comes first, but the longer `Disallow: /SutraFilesGen/*` wins."""
    pr = rules("sutra.oslpr.org")
    assert not pr.can_fetch(UA, "https://sutra.oslpr.org/SutraFilesGen/159088/ps0787-Ent.docx")
    assert not pr.can_fetch(UA, "https://sutra.oslpr.org/SutraFiles/152806/PC0164.doc")
    assert not pr.can_fetch(UA, "https://sutra.oslpr.org/admin")
    assert pr.can_fetch(UA, "https://sutra.oslpr.org/")
    assert pr.can_fetch(UA, "https://sutra.oslpr.org/medidas/152806")
    assert pr.can_fetch(UA, "https://sutra.oslpr.org/medidas?page=3")
    assert not pr.can_fetch("GPTBot/1.0", "https://sutra.oslpr.org/")
    old = urllib.robotparser.RobotFileParser()
    old.parse(fixture("sutra.oslpr.org").splitlines())
    assert old.can_fetch(UA, "https://sutra.oslpr.org/SutraFilesGen/159088/ps0787-Ent.docx")


# --- RFC 9309 rules --------------------------------------------------------------------------


def test_a_group_naming_kestrel_is_used_instead_of_star() -> None:
    text = (
        "User-agent: *\nDisallow: /\n\n"
        "User-agent: Googlebot\nUser-agent: kestrel\nDisallow: /private/\n\n"
        "User-agent: KESTREL/2.0\nDisallow: /drafts\n"
    )
    found = robots.parse(text)
    assert found.can_fetch(UA, "/bills/1")
    assert not found.can_fetch(UA, "/private/x")
    assert not found.can_fetch(UA, "/drafts/1")  # every group that names us is merged
    assert not found.can_fetch("OtherBot/1", "/bills/1")
    # A longer token that only starts with ours is another crawler.
    assert robots.parse("User-agent: kestrelbot\nDisallow: /\n").can_fetch(UA, "/x")


def test_star_groups_are_merged_and_blank_lines_end_nothing() -> None:
    text = "User-agent: *\n\nDisallow: /a\n\nUser-agent: *\nDisallow: /b\n"
    found = robots.parse(text)
    assert not found.can_fetch(UA, "/a/1") and not found.can_fetch(UA, "/b/1")
    assert found.can_fetch(UA, "/c")


def test_longest_match_and_allow_wins_a_tie() -> None:
    found = robots.parse(
        "User-agent: *\nDisallow: /docs/\nAllow: /docs/public/\nAllow: /x\nDisallow: /x\n"
    )
    assert found.can_fetch(UA, "/docs/public/a.pdf")
    assert not found.can_fetch(UA, "/docs/secret.pdf")
    assert found.can_fetch(UA, "/x")


def test_wildcards_and_end_anchor() -> None:
    found = robots.parse("User-agent: *\nDisallow: /*.pdf$\nDisallow: /fish*\nAllow: /fish/ok$\n")
    assert not found.can_fetch(UA, "/a/b.pdf")
    assert found.can_fetch(UA, "/a/b.pdf?download=1")  # `$` anchors the end of the path
    assert not found.can_fetch(UA, "/fishing")
    assert found.can_fetch(UA, "/fish/ok")
    assert not found.can_fetch(UA, "/fish/ok/more")


def test_empty_disallow_rules_before_a_user_agent_and_no_groups() -> None:
    assert robots.parse("User-agent: *\nDisallow:\n").can_fetch(UA, "/anything")
    assert robots.parse("Disallow: /\nUser-agent: *\nAllow: /\n").can_fetch(UA, "/x")
    assert robots.parse("").can_fetch(UA, "/x")
    assert robots.parse("User-agent: Googlebot\nDisallow: /\n").can_fetch(UA, "/x")
    assert robots.parse("User-agent: *\nDisallow: /\n").can_fetch(UA, "/robots.txt")


def test_percent_encoding_compares_equal() -> None:
    found = robots.parse(
        "User-agent: *\nDisallow: /a%7eb\nDisallow: /House Bills/\nDisallow: /café\n"
    )
    assert not found.can_fetch(UA, "/a~b")
    assert not found.can_fetch(UA, "/a%7Eb")
    assert not found.can_fetch(UA, "/House%20Bills/HB1.pdf")
    assert not found.can_fetch(UA, "/caf%C3%A9")
    assert found.can_fetch(UA, "/House%2520Bills/")


def test_crawl_delay_comes_from_the_selected_groups() -> None:
    text = "User-agent: *\nCrawl-delay: 5\n\nUser-agent: kestrel\nCrawl-delay: 2\nDisallow: /x\n"
    assert crawl_delay(text, UA) == 2.0  # our own group, not the `*` one
    assert crawl_delay(text, "OtherBot/1") == 5.0
    # A delay in a second `*` group still counts (ilga.gov, decision 0188).
    assert crawl_delay("User-agent: *\nDisallow: /a\n\nUser-agent: *\nCrawl-delay: 10\n", UA) == 10
    assert crawl_delay("User-agent: Googlebot\nCrawl-delay: 99\n", UA) is None


# --- every fetcher reads robots.txt through the one parser -----------------------------------


class _Reply:
    def __init__(self, url: str, status: int, body: bytes) -> None:
        self.url, self.status, self._body = url, status, body
        self.headers = self

    def get_content_type(self) -> str:
        return "text/plain"

    def get(self, name: str) -> None:
        return None

    def geturl(self) -> str:
        return self.url

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Reply:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def _site(
    monkeypatch: pytest.MonkeyPatch, module: Any, answers: dict[str, tuple[int, bytes]]
) -> list[str]:
    seen: list[str] = []

    def urlopen(request: Any, timeout: float = 0, **_: Any) -> _Reply:
        url = request.full_url
        seen.append(url)
        status, body = answers.get(url, (200, b"page"))
        if status >= 400:
            raise urllib.error.HTTPError(url, status, "x", _Reply(url, status, b""), None)  # type: ignore[arg-type]
        return _Reply(url, status, body)

    if hasattr(module, "_urlopen"):  # PoliteClient's kept-open connections (decision 0365)
        monkeypatch.setattr(module, "_urlopen", urlopen)
    else:
        monkeypatch.setattr(module.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(module.time, "sleep", lambda s: None)
    return seen


@pytest.fixture
def quiet(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))


def test_the_polite_client_refuses_oklahoma_pdfs(
    monkeypatch: pytest.MonkeyPatch, quiet: None
) -> None:
    body = (FIXTURES / "oklegislature.gov.txt").read_bytes()
    seen = _site(monkeypatch, http, {"https://www.oklegislature.gov/robots.txt": (200, body)})
    client = PoliteClient(UA, min_interval=0)
    with pytest.raises(RobotsDisallowed):
        client.get("https://www.oklegislature.gov/cf_pdf/2025-26%20INT/hB/HB1001%20INT.PDF")
    assert seen == ["https://www.oklegislature.gov/robots.txt"]


def test_a_robots_txt_server_error_means_try_later(
    monkeypatch: pytest.MonkeyPatch, quiet: None
) -> None:
    """RFC 9309 2.3.1.4: an unreachable robots.txt disallows everything. The fetch fails as a
    network error does, so the job is tried again later, and robots.txt is read again then."""
    answers = {"https://example.org/robots.txt": (503, b"")}
    seen = _site(monkeypatch, http, answers)
    client = PoliteClient(UA, min_interval=0)
    with pytest.raises(RobotsUnavailable):
        client.get("https://example.org/a")
    assert isinstance(RobotsUnavailable("x"), OSError)
    # Within the wait it is not asked again; after it, it is.
    with pytest.raises(RobotsUnavailable):
        client.get("https://example.org/b")
    assert seen == ["https://example.org/robots.txt"]
    client._robots_failed["example.org"] -= http.ROBOTS_RETRY_SECONDS + 1
    answers["https://example.org/robots.txt"] = (200, b"User-agent: *\nDisallow: /b\n")
    assert client.get("https://example.org/a").body == b"page"
    with pytest.raises(RobotsDisallowed):
        client.get("https://example.org/b")


def test_a_missing_robots_txt_still_allows_everything(
    monkeypatch: pytest.MonkeyPatch, quiet: None
) -> None:
    _site(monkeypatch, http, {"https://example.org/robots.txt": (404, b"")})
    assert PoliteClient(UA, min_interval=0).get("https://example.org/a").body == b"page"


def test_the_backfill_fetcher_uses_the_same_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KESTREL_BOT_DOMAIN", "kestrel.test")
    monkeypatch.setenv("SCRAPER_CONTACT_EMAIL", "bot@kestrel.test")
    body = (FIXTURES / "leg.colorado.gov.txt").read_bytes()
    _site(monkeypatch, backfill_fetch, {"https://leg.colorado.gov/robots.txt": (200, body)})
    fetcher = backfill_fetch.Fetcher()
    with pytest.raises(PermissionError):
        fetcher.get("https://leg.colorado.gov/bill_files/110632/download")
    assert fetcher.get("https://leg.colorado.gov/bills/hb24-1001").body == b"page"


def test_the_open_states_image_carries_the_same_parser() -> None:
    """The scraper image's build context is infra/openstates, so it holds a copy of the module;
    the copy must stay byte-identical."""
    ours = ROOT / "services" / "ingest" / "src" / "kestrel_ingest" / "robots.py"
    theirs = ROOT / "infra" / "openstates" / "kestrel_robots.py"
    assert theirs.read_bytes() == ours.read_bytes()
    assert (
        "COPY kestrel_os_update.py kestrel_robots.py"
        in (ROOT / "infra" / "openstates" / "Dockerfile").read_text()
    )


def test_the_open_states_wrapper_refuses_oklahoma(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    fake = types.ModuleType("requests")

    class RequestException(Exception):
        pass

    class Response:
        def __init__(self, url: str) -> None:
            self.status_code = 200
            self.text = fixture("oklegislature.gov") if url.endswith("/robots.txt") else "page"

    class Session:
        def request(self, method: str, url: str, *args: object, **kwargs: object) -> Response:
            calls.append(url)
            return Response(url)

    fake.RequestException = RequestException  # type: ignore[attr-defined]
    fake.Session = Session  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "requests", fake)
    path = ROOT / "infra" / "openstates" / "kestrel_os_update.py"
    spec = importlib.util.spec_from_file_location("kestrel_os_update_k236", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    wrapper: Any = module
    rules_ = wrapper.Rules(UA, set(), 0)
    rules_.wait = lambda host: None
    wrapper.install(rules_)
    with pytest.raises(wrapper.RobotsDisallowed):
        wrapper.requests.Session().request("GET", "https://www.oklegislature.gov/BillInfo.aspx")
    assert calls == ["https://www.oklegislature.gov/robots.txt"]
