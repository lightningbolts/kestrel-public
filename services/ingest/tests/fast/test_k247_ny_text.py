"""K-247 (decision 0327): New York bill text in bulk from Open Legislation, and the API's own
per-host rate.

The bill texts are recorded from the real source (rule 14): the Assembly's text page for S1234,
A500 and K100 of 2025 (`nyassembly.gov/leg/?...&Text=Y`, the LBDC print text with its margin
numbers, the same text Open Legislation serves as `fullText`) and the keyless PDFs of S1234 and
A500 from legislation.nysenate.gov. Open Legislation's JSON needs the key, which only the
production secret holds, so the bill responses are the K-107 shape files with the recorded text
put in `fullText` (see the fixtures' README). No test calls a live source.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest import http
from kestrel_ingest.adapters.ny_nysenate import endpoints
from kestrel_ingest.adapters.ny_nysenate import text as ny_text
from kestrel_ingest.adapters.ny_nysenate.parse import NY, ShapeChanged
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text.fetch import read_text

from fast.kit import Recorded, ReplayHttp, count

from .test_k107_ny_db import KEY, backfilled

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ny_nysenate"
TEXT = FIXTURES / "text"
SHAPE = FIXTURES / "shape"


def recorded_text(print_no: str) -> str:
    """The print text inside the Assembly page's <pre>, as recorded."""
    page = (TEXT / f"assembly-text-2025-{print_no}.html").read_text(encoding="utf-8")
    [pre] = re.findall(r"<pre[^>]*>(.*?)</pre>", page, re.S)
    return html.unescape(re.sub(r"<[^>]+>", "", pre))


def bill_response(shape: str, texts: dict[str, str]) -> bytes:
    """A K-107 shape bill response with these print numbers' `fullText` filled in."""
    doc = json.loads((SHAPE / shape).read_bytes())
    for amendment in doc["result"]["amendments"]["items"].values():
        amendment["fullTextFormats"] = ["PLAIN"]
        amendment["fullText"] = texts.get(amendment["printNo"], "")
    return json.dumps(doc).encode()


# --- reading ------------------------------------------------------------------------------------


@pytest.mark.parametrize("print_no", ["S1234", "A500"])
def test_plain_text_reads_as_the_pdf_does(print_no: str) -> None:
    """The plain text gives the very text and page and line table the fleet reads from the
    PDF, so versions from either source diff and cite alike."""
    plain = ny_text.read_plain(recorded_text(print_no))
    pdf = read_text("u", (TEXT / f"pdf-2025-{print_no}.pdf").read_bytes(), "application/pdf")
    assert plain.text == pdf.text
    assert [(ln.page, ln.line, ln.char_start, ln.char_end) for ln in plain.lines] == [
        (ln.page, ln.line, ln.char_start, ln.char_end) for ln in pdf.lines
    ]
    assert plain.page_count == pdf.page_count == 2
    assert len(plain.lines) > 40


def test_a_resolution_without_margin_numbers_reads_unlined() -> None:
    plain = ny_text.read_plain(recorded_text("K100"))
    assert plain.lines == ()
    assert plain.text.startswith("Senate Resolution No. 314")
    assert "WHEREAS, It is the custom of this Legislative Body" in plain.text


def test_version_texts_and_shape_errors() -> None:
    body = bill_response("bill-2025-A3005.json", {"A3005": "x", "A3005B": "  "})
    assert ny_text.version_texts(body) == {"A3005": "x"}  # blank and missing texts left out
    with pytest.raises(ShapeChanged):
        ny_text.version_texts(b'{"success": false, "message": "A valid API key is needed"}')
    with pytest.raises(ShapeChanged):
        ny_text.version_texts(b"<html>")


def test_version_urls_of_both_sources() -> None:
    assert ny_text.bill_of("https://legislation.nysenate.gov/pdf/bills/2025/S1234A") == (
        2025,
        "S1234",
        "S1234A",
    )
    # Open States stores the same PDF over http.
    assert ny_text.bill_of("http://legislation.nysenate.gov/pdf/bills/2025/A500") == (
        2025,
        "A500",
        "A500",
    )
    assert ny_text.bill_of("https://nyassembly.gov/leg/?bn=A00500&term=2025&Text=Y") is None
    assert endpoints.bill_text(2025, "S1234") == (
        "https://legislation.nysenate.gov/api/3/bills/2025/S1234?view=default&fullTextFormat=PLAIN"
    )


# --- the host's own rate ------------------------------------------------------------------------


def test_the_ny_api_host_has_its_own_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KESTREL_HOST_RATES", raising=False)
    client = http.PoliteClient("Kestrel/test")
    assert client.interval("legislation.nysenate.gov") == pytest.approx(1 / 9)
    assert client.interval("nyassembly.gov") == 1.0  # every other host keeps 1 a second
    assert client.interval("wslwebservices.leg.wa.gov") == 1.0
    # A longer Crawl-delay still wins.
    client._intervals["legislation.nysenate.gov"] = 5.0
    assert client.interval("legislation.nysenate.gov") == 5.0
    # A client that asks for no spacing at all (warm.py) keeps none.
    assert http.PoliteClient("t", min_interval=0).interval("legislation.nysenate.gov") == 0


def test_the_rate_setting_only_lowers(monkeypatch: pytest.MonkeyPatch) -> None:
    rates = http.host_rates(
        {"KESTREL_HOST_RATES": "legislation.nysenate.gov=4, nyassembly.gov=20, x=y"}
    )
    assert rates["legislation.nysenate.gov"] == 4.0
    assert "nyassembly.gov" not in rates and "x" not in rates
    raised = http.host_rates({"KESTREL_HOST_RATES": "legislation.nysenate.gov=30"})
    assert raised["legislation.nysenate.gov"] == 9.0
    monkeypatch.setenv("KESTREL_HOST_RATES", "legislation.nysenate.gov=2")
    assert http.PoliteClient("t").interval("legislation.nysenate.gov") == 0.5


def test_shared_pacing_pads_only_other_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    """A database slot is padded by the measured margin for an ordinary host (`http._margin`,
    decision 0365); the approved rate already keeps its buffer, so its slot is not padded
    (else 9 a second would become under 3)."""
    seen: list[tuple[str, float, float]] = []

    def fake_db(host: str, gap: float, margin: float = http._DB_MARGIN) -> bool:
        seen.append((host, gap, margin))
        return True

    monkeypatch.delenv("KESTREL_HOST_RATES", raising=False)
    monkeypatch.setattr(http, "_wait_db", fake_db)
    client = http.PoliteClient("Kestrel/test")
    client._wait("legislation.nysenate.gov")
    client._wait("nyassembly.gov")
    assert seen == [
        ("legislation.nysenate.gov", pytest.approx(1 / 9), 0.0),
        ("nyassembly.gov", 1.0, http._margin()),
    ]
    assert 0 < http._margin() <= http._DB_MARGIN


# --- the load against a scratch database --------------------------------------------------------

A500_TEXT = recorded_text("A500")
A500_AMENDED = A500_TEXT.replace("Section 1.", "Section 1. (amended)", 1)


def routes(statuses: dict[str, int] | None = None) -> ReplayHttp:
    bodies = {
        "S1234": bill_response("bill-2025-S1234-before.json", {"S1234": recorded_text("S1234")}),
        "A500": bill_response("bill-2025-A500.json", {"A500": A500_TEXT}),
        # Two of A3005's four versions are printed: the other two have no text yet.
        "A3005": bill_response(
            "bill-2025-A3005.json", {"A3005": A500_TEXT, "A3005A": A500_AMENDED}
        ),
    }
    return ReplayHttp(
        {
            endpoints.keyed(endpoints.bill_text(2025, base), KEY): Recorded(
                body, status=(statuses or {}).get(base, 200)
            )
            for base, body in bodies.items()
        }
    )


def queue_fetch_jobs(conn: Any) -> None:
    """The fleet's jobs, as the normalizer and the text backlog queue them."""
    conn.cursor().execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, host)"
        " select 'fetch_text', jsonb_build_object('version_id', v.id), 'fetch_text:' || v.id,"
        " 'legislation.nysenate.gov' from core.bill_versions v on conflict do nothing"
    )
    conn.commit()


def snapshot_state(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute("select id, content_hash, changed_at from core.bills order by id")
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def load(conn: Any, store: LocalRawStore, replay: ReplayHttp) -> ny_text.Loaded:
    return ny_text.load(
        conn, store, endpoints.KeyedClient(replay, KEY), sessions=[2025], sleep=lambda _s: None
    )


def test_bulk_load_fills_versions_and_settles_jobs(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    queue_fetch_jobs(conn)
    before = snapshot_state(conn)
    events = count(conn, "select count(*) from core.bill_events")
    replay = routes()

    first = load(conn, store, replay)

    assert first.status == "succeeded", first.errors
    assert first.counts["bills"] == 3 and first.counts["fetched"] == 3
    assert first.counts["published"] == 4  # S1234, A500, A3005, A3005A
    assert first.counts["no_text"] == 2  # A3005B and A3005C are not printed yet
    assert first.counts["jobs_settled"] == 4
    assert len(replay.urls) == 3  # one request per bill, not per version
    cur = conn.cursor()
    cur.execute("select kind from ingest.runs where id = %s", (first.run_id,))
    assert cur.fetchone()[0] == "backfill"  # rule 5: the first load is a backfill
    conn.commit()
    # Raw payloads first (rule 3), with no key in any stored URL.
    assert (
        count(conn, "select count(*) from ingest.raw_objects where source = %s", ny_text.SOURCE)
        == 3
    )
    assert count(conn, "select count(*) from ingest.raw_objects where url like %s", f"%{KEY}%") == 0
    # The text, its line map and sections, as the fleet writes them.
    assert count(conn, "select count(*) from core.bill_versions where text_sha256 is not null") == 4
    assert (
        count(
            conn,
            "select count(*) from core.bill_version_line_maps m join core.bill_versions v"
            " on v.id = m.version_id where v.url like %s",
            "%/2025/S1234",
        )
        == 1
    )
    assert count(conn, "select count(*) from core.bill_version_sections") > 0
    assert count(conn, "select count(*) from core.bill_version_diffs") == 1  # A3005 to A3005A
    # The fleet has nothing left to fetch for them; the unprinted versions keep their jobs.
    assert (
        count(
            conn, "select count(*) from ingest.jobs where kind = 'fetch_text' and status = 'done'"
        )
        == 4
    )
    assert (
        count(
            conn,
            "select count(*) from ingest.jobs where kind = 'fetch_text' and status = 'pending'",
        )
        == 2
    )
    # Rule 4: text is not part of the snapshot. No event either.
    assert snapshot_state(conn) == before
    assert count(conn, "select count(*) from core.bill_events") == events

    second = load(conn, store, replay)
    assert second.status == "succeeded"
    cur.execute("select kind from ingest.runs where id = %s", (second.run_id,))
    assert cur.fetchone()[0] == "live"
    conn.commit()
    # Only A3005's two unprinted versions are still wanted: one request, nothing new written.
    assert second.counts["bills"] == 1 and second.counts["published"] == 0
    assert len(replay.urls) == 4
    assert count(conn, "select count(*) from core.bill_versions where text_sha256 is not null") == 4
    assert snapshot_state(conn) == before


def test_a_failed_bill_waits_for_the_next_start(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    result = load(conn, store, routes({"A500": 404}))
    assert result.status == "partial"
    assert result.counts["http_error"] == 1
    assert result.errors[0]["ref"] == "2025/A500"
    # The 404 is stored raw too, so its body is there to read.
    assert count(conn, "select count(*) from ingest.raw_objects where http_status = 404") == 1
    assert result.counts["published"] == 3


class Busy:
    """Answers 429 twice, then the recorded response."""

    def __init__(self, replay: ReplayHttp) -> None:
        self.replay = replay
        self.calls = 0

    def get(self, url: str, **_kw: Any) -> Response:
        self.calls += 1
        if self.calls <= 2:
            return Response(url, 429, "application/json", b"{}")
        return self.replay.get(url)


def test_429_waits_and_tries_again() -> None:
    url = endpoints.keyed(endpoints.bill_text(2025, "S1234"), KEY)
    busy = Busy(ReplayHttp({url: Recorded(b"{}")}))
    waits: list[float] = []
    part = ny_text.fetch_bill(endpoints.KeyedClient(busy, KEY), 2025, "S1234", waits.append)
    assert part.http_status == 200 and busy.calls == 3
    assert waits == [1.0, 2.0]
    assert KEY not in part.url


def test_no_key_skips_new_york(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any
) -> None:
    monkeypatch.delenv(endpoints.KEY_VAR, raising=False)
    monkeypatch.setenv(endpoints.KEYS_FILE_VAR, str(tmp_path / "none.env"))
    assert ny_text.main([]) == 0
    assert "ny-nysenate-text: skipped: no key (NEW_YORK_API_KEY)" in capsys.readouterr().out
    assert ny_text.main(["--workers", "9"]) == 2  # more than the key's 4 at once


def test_no_ny_row_is_wanted_without_its_pdf_url(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    assert NY and sum(len(v) for v in ny_text.wanted(conn, [2025]).values()) == 6
    assert ny_text.wanted(conn, [2023]) == {}
