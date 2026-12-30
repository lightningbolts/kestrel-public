"""The cache warmer opens every public list for every legislature, paced and bounded (K-189)."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from kestrel_ingest import http, warm
from kestrel_ingest.http import PoliteClient


def test_paths_cover_every_legislature_and_congress() -> None:
    found = warm.paths()
    assert found[: len(warm.SECTIONS)] == list(warm.SECTIONS)
    assert "/bills?state=wa" in found
    assert "/bills?state=dc" in found
    assert "/bills?state=pr" in found
    assert "/votes?state=us" in found
    assert "/people?leg=il" in found
    assert "/dashboards/ny" in found
    # 50 states, D.C., Puerto Rico, and Congress, four pages each; then each topic's bills (K-1033).
    assert len(found) == len(warm.SECTIONS) + 53 * len(warm.PER_LEGISLATURE) + len(warm.TOPICS)
    assert found[-22:] == [f"/bills?topic={topic}" for topic in warm.TOPICS]
    assert len(set(found)) == len(found)


def test_topics_match_the_bill_list_and_the_deploy_script() -> None:
    """BILL_TOPICS, the warmer's topics, and the deploy script's are one list (K-1033)."""
    root = Path(__file__).resolve().parents[3]
    ts = (root / "apps" / "web" / "lib" / "bill-filters.ts").read_text()
    start = ts.index("export const BILL_TOPICS")
    web = re.findall(r'\{ value: "([^"]+)"', ts[start : ts.index("] as const;", start)])
    assert len(web) == 22
    assert list(warm.TOPICS) == web
    sh = (root / "scripts" / "deploy" / "warm-pages.sh").read_text()
    listed = re.search(r"^topics=\((.*?)\)", sh, re.DOTALL | re.MULTILINE)
    assert listed and listed[1].split() == web
    assert 'pages+=("/bills?topic=$topic")' in sh


def test_each_compared_word_comes_round_within_seven_hours() -> None:
    """K-1093: two comparison pages a run, every word before its kept answer is a day old."""
    runs = [warm.compared(1_790_000_000 + n * warm.RUN_SECONDS) for n in range(14)]
    assert all(len(run) == warm.COMPARED_PER_RUN for run in runs)
    opened = {page for run in runs[: len(warm.COMPARED) // warm.COMPARED_PER_RUN] for page in run}
    assert len(opened) == len(warm.COMPARED) == len(set(warm.COMPARED))
    assert "/dashboards/topics?q=short-term+rentals" in opened
    copy = Path(__file__).resolve().parents[3] / "apps" / "web" / "lib" / "topics" / "copy.ts"
    text = copy.read_text()
    examples = re.findall(
        r'^  "([^"]+)",$', text[text.index("TOPIC_EXAMPLES") :].split("]")[0], re.M
    )
    # The narrow example answers at once and is not kept.
    assert set(examples) - {"ice cream shop zoning"} <= set(warm.COMPARED)


def test_warm_counts_slow_and_failed_pages() -> None:
    now = [0.0]
    took = {"/a": 0.2, "/b": 2.5, "/c": 0.1}
    status = {"/a": 200, "/b": 200, "/c": 503}
    seen: list[str] = []

    def get(url: str) -> int:
        path = url.removeprefix("https://site.test")
        seen.append(url)
        now[0] += took[path]
        return status[path]

    logged: list[str] = []
    result = warm.warm(
        "https://site.test/", get, ["/a", "/b", "/c"], clock=lambda: now[0], log=logged.append
    )
    assert seen == ["https://site.test/a", "https://site.test/b", "https://site.test/c"]
    assert (result.opened, result.slow, result.failed, result.skipped) == (3, 1, 1, 0)
    assert logged == ["/b: 2.5s", "/c: status 503"]


def test_warm_stops_at_the_deadline() -> None:
    now = [0.0]

    def get(url: str) -> int:
        now[0] += 10.0
        return 200

    result = warm.warm(
        "https://site.test",
        get,
        ["/a", "/b", "/c", "/d"],
        clock=lambda: now[0],
        deadline=15.0,
        log=lambda _: None,
    )
    assert (result.opened, result.skipped) == (2, 2)


def test_warm_stops_when_the_site_is_under_strain() -> None:
    now = [0.0]
    took = {"/a": 0.2, "/b": 30.0, "/c": 0.3, "/d": 6.0, "/e": 0.1, "/f": 0.1, "/g": 0.1}
    status = {"/a": 200, "/b": 0, "/c": 500, "/d": 200, "/e": 200, "/f": 200, "/g": 200}
    seen: list[str] = []

    def get(url: str) -> int:
        path = url.removeprefix("https://site.test")
        seen.append(path)
        now[0] += took[path]
        return status[path]

    logged: list[str] = []
    result = warm.warm(
        "https://site.test",
        get,
        list(took),
        clock=lambda: now[0],
        sleep=lambda s: None,
        log=logged.append,
    )
    # /b gave no answer, /c failed, /d took over 5 s: three strained pages stop the run.
    assert seen == ["/a", "/b", "/c", "/d"]
    assert (result.opened, result.strained, result.skipped) == (4, 3, 3)
    assert logged[-1] == (
        "site under strain (3 pages failed or took over 5s), stopping; 3 pages left"
    )


def test_a_slow_refresh_under_five_seconds_does_not_stop_the_run() -> None:
    now = [0.0]

    def get(url: str) -> int:
        now[0] += 4.0
        return 200

    result = warm.warm(
        "https://site.test",
        get,
        ["/a", "/b", "/c", "/d"],
        clock=lambda: now[0],
        sleep=lambda s: None,
        log=lambda _: None,
    )
    assert (result.opened, result.slow, result.strained, result.skipped) == (4, 4, 0, 0)


def test_without_app_url_nothing_is_sent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("APP_URL", raising=False)

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("no request without APP_URL")

    monkeypatch.setattr(warm, "PoliteClient", refuse)
    assert warm.main([]) == 0
    assert "APP_URL is not set" in capsys.readouterr().out


def test_requests_are_a_second_apart_and_the_wait_is_not_timed() -> None:
    now = [0.0]
    starts: list[float] = []
    slept: list[float] = []

    def get(url: str) -> int:
        starts.append(now[0])
        now[0] += 0.3
        return 200

    def sleep(s: float) -> None:
        slept.append(round(s, 6))
        now[0] += s

    result = warm.warm(
        "https://site.test",
        get,
        ["/a", "/b", "/c"],
        clock=lambda: now[0],
        sleep=sleep,
        log=lambda _: None,
    )
    assert starts == [0.0, 1.0, 2.0]
    assert slept == [0.7, 0.7]
    assert result.slow == 0


def test_the_warmer_opens_no_database_connection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("KESTREL_SHARED_PACING", "1")
    monkeypatch.setenv("KESTREL_NORMALIZER_DATABASE_URL", "postgresql://nowhere.invalid/x")
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))

    def no_db(*_: object, **__: object) -> bool:
        raise AssertionError("the warmer must not reserve a slot in the database")

    monkeypatch.setattr(http, "_wait_db", no_db)
    # The client main() builds: it paces nothing, so it never reaches the database.
    PoliteClient("test", min_interval=0.0)._wait("site.test")


def test_robots_txt_is_read_a_second_before_the_first_page(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[tuple[str, float]] = []
    now = [0.0]

    class Fake:
        def __init__(self, *_: object, **__: object) -> None:
            self.robots = False

        def allowed(self, url: str) -> bool:
            if not self.robots:
                self.robots = True
                events.append(("robots", now[0]))
            return True

        def get(self, url: str) -> http.Response:
            events.append((url, now[0]))
            return http.Response(url, 200, "text/html", b"")

    def sleep(s: float) -> None:
        now[0] += s

    monkeypatch.setenv("APP_URL", "https://site.test")
    monkeypatch.setattr(warm, "PoliteClient", Fake)
    monkeypatch.setattr(warm, "live_user_agent", lambda: "test")
    monkeypatch.setattr(warm, "paths", lambda: ["/a", "/b"])
    monkeypatch.setattr(warm, "compared", lambda now: [])
    monkeypatch.setattr(time, "sleep", sleep)
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    assert warm.main([]) == 0
    assert events == [("robots", 0.0), ("https://site.test/a", 1.0), ("https://site.test/b", 2.0)]
