from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from kestrel_ingest.benchmark.feeds import observations, timestamp
from kestrel_ingest.benchmark.report import HOPS, markdown
from latency_oracle import summarize

FIX = Path(__file__).parent / "fixtures" / "benchmark"
NOW = datetime(2026, 6, 1, 11, tzinfo=UTC)


def test_recorded_sources():
    house = observations("us-house-floor", (FIX / "house.xml").read_bytes())
    assert house["ref:46781"].actual == datetime(2026, 11, 18, 22, 28, 37, tzinfo=UTC)
    assert house["ref:46781"].reported.minute == 29
    wa = observations("wa-wslws", (FIX / "wa.xml").read_bytes())
    assert len(wa) == 1
    assert next(iter(wa)).startswith("wa:2025-2026:HB:1104:2026-02-11:")
    assert next(iter(wa.values())).actual is None


def test_diff():
    def feed(stage):
        return observations("rss", (FIX.parent / "k760_lag" / f"rss_{stage}.xml").read_bytes())

    before, after = feed("before"), feed("after")
    assert after.keys() - before.keys() == {"ref:item-2"}
    assert after["ref:item-2"].reported == NOW


@pytest.mark.parametrize(
    "body",
    [
        b'{"updatedAt":"2026-06-01T04:00:00-07:00"}',
        b'<feed xmlns="urn:atom"><entry><updated>2026-06-01T11:00:00Z</updated></entry></feed>',
        b"<event><timestamp>2026-06-01T11:00:00Z</timestamp></event>",
        b'{"headers":{"Last-Modified":"Mon, 01 Jun 2026 11:00:00 GMT"}}',
    ],
)
def test_reported(body):
    assert next(iter(observations("feed", body).values())).reported == NOW
    assert timestamp("2026-06-01") is None
    assert timestamp("2026-06-01T11:00") is None


def test_metrics():
    rows = []
    for j, n in [("wa", 1), ("or", 3)]:
        rows.append(
            dict(
                jurisdiction=j,
                occurred_at=NOW,
                source_posted_at=NOW + timedelta(seconds=n),
                fetched_at=NOW + timedelta(seconds=4),
                detected_at=NOW + timedelta(seconds=6),
                queued_at=NOW + timedelta(seconds=7),
                delivered_at=NOW + timedelta(seconds=9),
                target_ms=4000,
            )
        )
    rows.append(dict(jurisdiction="or", date_lag_days=1, detected_at=NOW))
    rows.append(dict(jurisdiction="in", date_lag_days=-25, detected_at=NOW))
    rows.append(dict(jurisdiction="ks", date_lag_days=310, detected_at=NOW))
    result = summarize(rows)
    overall = result["overall"]
    assert overall["within_target"] == 1
    assert overall["compared"] == 2
    assert overall["within_subminute"] == 2
    assert overall["subminute_compared"] == 2
    assert overall["within_subminute_detect"] == 2
    assert overall["subminute_detect_compared"] == 2
    assert overall["date_lag_future_count"] == 1
    assert overall["date_lag_historical_count"] == 1
    assert result["in"]["date_lag_future_count"] == 1
    assert result["ks"]["date_lag_historical_count"] == 1
    hops = overall["metrics"]
    assert [hops["actual_to_posted_ms"][k] for k in ("p50", "p95", "p99", "max")] == [
        2000,
        2900,
        2980,
        3000,
    ]
    assert hops["actual_to_delivered_ms"]["count"] == 2
    assert hops["date_lag_days"]["count"] == 3
    assert [x["p50"] for x in result["wa"]["metrics"].values()][:9] == [
        1000,
        3000,
        2000,
        1000,
        2000,
        5000,
        8000,
        6000,
        9000,
    ]
    assert result["wa"]["metrics"]["detected_to_delivered_ms"]["p50"] == 3000
    assert "posted_to_detected_ms" in markdown(result)
    assert summarize([])["overall"]["metrics"]["posted_to_detected_ms"]["p50"] is None


def test_schema():
    schema = Path(__file__).resolve().parents[3] / "packages/schema"
    sql = (schema / "alembic/versions/k870_latency_benchmarks.sql").read_text()
    assert sql in (schema / "schema.sql").read_text()


def test_official_identities():
    votes = observations("us-votes", (FIX.parent / "k07/senate/vote_menu_119_2.xml").read_bytes())
    assert set(votes) == {f"ref:us-senate-119-2-{n}" for n in range(267, 273)}
    bills = observations(
        "wa-wslws", (FIX.parent / "wa_wslws/live/introduced-since-2026-02-11.xml").read_bytes()
    )
    assert "ref:2025-26/HB 2289" in bills
    batch = observations(
        "govinfo-billstatus", (FIX.parent / "k07/billstatus/feed-a.xml").read_bytes()
    )
    assert batch["ref:BILLSTATUS-2026-11-17T00:16:02Z"].reported == datetime(
        2026, 11, 17, 0, 17, tzinfo=UTC
    )


def test_metadata_clocks_are_distinct():
    item = observations(
        "custom",
        b'{"votes":[{"source_key":"a",'
        b'"actionTime":"2026-06-01T10:00:00Z","updatedAt":"2026-06-01T11:00:00Z"}]}',
        "Mon, 01 Jun 2026 12:00:00 GMT",
    )["ref:a"]
    assert item.actual == NOW - timedelta(hours=1)
    assert item.reported == NOW
    assert item.posted is None
    assert (
        observations("rss", b'[{"id":2}]', "Mon, 01 Jun 2026 11:00:00 GMT")["ref:2"].reported == NOW
    )


def test_registry_and_replay(capsys):
    import json

    from kestrel_ingest.backfill.seed import BY_ABBR
    from kestrel_ingest.benchmark.probe import checks, jurisdiction, replay

    for name in [*BY_ABBR, "us", "ocd-jurisdiction/country:us/state:wa/place:seattle/government"]:
        jid = jurisdiction(name)
        assert checks(jid, "official", "https://example.gov/feed")[0].jurisdiction_id == jid
    assert len(checks(jurisdiction("wa"), "wa-wslws", None)[0].urls) == 2
    replay(
        None,
        jurisdiction("us"),
        "rss",
        "fixture:",
        [FIX.parent / "k760_lag" / f"rss_{stage}.xml" for stage in ("before", "after", "after")],
        NOW,
    )
    assert [json.loads(line)["new"] for line in capsys.readouterr().out.splitlines()] == [
        [],
        ["ref:item-2"],
        [],
    ]


@pytest.mark.parametrize("fmt", ["markdown", "json"])
def test_report_cli(fmt, capsys, monkeypatch):
    import json
    from unittest.mock import MagicMock

    from kestrel_ingest.benchmark import __main__ as cli

    conn = MagicMock()
    cursor = conn.cursor.return_value
    # The counts, then each hop's count and percentiles; the last is the date lag (K-1132).
    row = [1, *[0] * 8, *[0, None] * len(HOPS), 1, [2, 2, 2, 2]]
    cursor.fetchall.return_value = [[None, *row], ["wa", *row]]
    monkeypatch.setenv("KESTREL_INGEST_DATABASE_URL", "local")
    monkeypatch.setattr(cli.db, "connect", lambda url: conn)
    monkeypatch.setattr("sys.argv", ["benchmark", "report", "--format", fmt, "--save"])
    cli.main()
    output = capsys.readouterr().out
    if fmt == "json":
        metrics = json.loads(output)["wa"]["metrics"]
        assert metrics["date_lag_days"]["p50"] == 2
        assert metrics["actual_to_detected_ms"]["missing_rate"] == 1
    else:
        assert "## wa (1 samples)" in output
    conn.commit.assert_called_once()


def test_jsonl(monkeypatch, tmp_path):
    from unittest.mock import MagicMock

    from kestrel_ingest.benchmark import __main__ as cli

    path = tmp_path / "times.jsonl"
    path.write_text(
        '{"event_id":1,"occurred_at":"2026-06-01T11:00:00Z"}\n'
        '{"sample_key":"early:a","occurred_at":"2026-06-01T11:00:00Z"}\n'
    )
    conn = MagicMock()
    monkeypatch.setenv("KESTREL_INGEST_DATABASE_URL", "local")
    monkeypatch.setattr(cli.db, "connect", lambda url: conn)
    monkeypatch.setattr("sys.argv", ["benchmark", "record-ground-truth", "--file", str(path)])
    cli.main()
    assert [c.args[1] for c in conn.cursor().execute.call_args_list] == [
        (NOW, "event:1", "event:1"),
        (NOW, "early:a", "early:a"),
    ]
    conn.commit.assert_called_once()


def test_polite_probe_archives_before_parsing(monkeypatch):
    from unittest.mock import MagicMock

    from kestrel_ingest.benchmark import probe
    from kestrel_ingest.http import Response

    log = []
    response = Response(
        "https://example.gov/", 200, "application/xml", (FIX / "wa.xml").read_bytes()
    )
    check = probe.checks(probe.jurisdiction("wa"), "wa-wslws", response.url)

    def fetch(client, url):
        assert client._own("example.gov") >= 1
        log.append("fetch")
        return response

    def archive(conn, store, run, raw):
        assert raw.parts[0].body == response.body
        log.append("archive")
        return {"feed": 1}

    def observe(*args):
        assert args[6] == 1
        log.append("parse")
        return 1

    monkeypatch.setattr(probe.Sentinel, "get", fetch)
    monkeypatch.setattr(probe, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(probe, "raw_store", MagicMock())
    monkeypatch.setattr(probe, "start_run", MagicMock(return_value=1))
    monkeypatch.setattr(probe, "finish_run", MagicMock())
    monkeypatch.setattr(probe, "store_raw", archive)
    monkeypatch.setattr(probe, "observe", observe)
    probe.poll(MagicMock(), check, None)
    assert log == ["fetch", "archive", "parse"]


def test_poll_stops_at_hours_deadline(monkeypatch):
    from unittest.mock import MagicMock

    from kestrel_ingest.benchmark import probe

    check = probe.checks(probe.jurisdiction("wa"), "openstates", "https://example.gov/feed")
    called = []
    monkeypatch.setattr(probe, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(probe, "raw_store", MagicMock())
    monkeypatch.setattr(probe.Sentinel, "get", lambda *a, **kw: called.append(1))
    probe.poll(MagicMock(), check, every=60, hours=0.0)
    assert called == []


def test_cli_refresh_runs_collect_and_report_save(monkeypatch, capsys):
    import json
    import sys
    from unittest.mock import MagicMock

    from kestrel_ingest.benchmark import __main__ as cli

    seen: list[str] = []
    fake_conn = MagicMock()
    monkeypatch.setenv("KESTREL_INGEST_DATABASE_URL", "postgres://test")
    monkeypatch.setattr(cli.db, "connect", lambda url: fake_conn)
    monkeypatch.setattr(cli, "collect", lambda conn, since, store: seen.append("collect") or 7)
    monkeypatch.setattr(
        cli,
        "report",
        lambda conn, since, until, event_type, save: (
            seen.append(f"report:{save}") or {"overall": {"samples": 12}}
        ),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["kestrel_ingest.benchmark", "refresh", "--collect-days", "14", "--report-days", "30"],
    )
    cli.main()
    assert seen == ["collect", "report:True"]
    assert json.loads(capsys.readouterr().out) == {"collected": 7, "samples": 12}
