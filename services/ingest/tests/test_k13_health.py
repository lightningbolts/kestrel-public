"""K-13 ingestion health check against a scratch database (decision 0019).

A stopped pipeline is simulated with an old last success in ingest.runs. Alerts go through the
real ntfy and Resend channels with a fake HTTP transport, so no test reaches a live service
(rule 14, AGENTS.md section 7 Safety).
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.health.check import BILL_DATA_SQL, SNAPSHOT_SQL, bill_sources, run_check
from kestrel_ingest.health.notify import (
    RESEND_TEST_INBOX,
    RESEND_URL,
    Channel,
    DiscordChannel,
    EmailChannel,
    NtfyChannel,
    SendError,
    channels_from_env,
)
from kestrel_ingest.notify import email as email_client

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
US = "ocd-jurisdiction/country:us/government"
OR = "ocd-jurisdiction/country:us/state:or/government"
MA = "ocd-jurisdiction/country:us/state:ma/government"
AR = "ocd-jurisdiction/country:us/state:ar/government"
CT = "ocd-jurisdiction/country:us/state:ct/government"
HI = "ocd-jurisdiction/country:us/state:hi/government"
NOW = datetime(2026, 11, 20, 18, 0, tzinfo=UTC)
NTFY = "https://ntfy.example.test/kestrel-health"


def admin(database: str, sql: str, params: tuple[Any, ...] = ()) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql, params)
    finally:
        conn.close()


class FakePost:
    """Records each POST. `fail` names URLs that answer with an error."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str], bytes]] = []
        self.fail: set[str] = set()

    def __call__(self, url: str, headers: Mapping[str, str], body: bytes) -> tuple[int, bytes]:
        if url in self.fail:
            raise SendError(f"{url} answered HTTP 500")
        self.calls.append((url, dict(headers), body))
        return 200, b'{"id": "test-message"}'

    def to(self, url: str) -> list[tuple[str, dict[str, str], bytes]]:
        return [c for c in self.calls if c[0] == url]


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{DB}_h{uuid.uuid4().hex[:8]}"
    admin("postgres", f'create database "{name}" template "{DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def conn(db: str) -> Iterator[Any]:
    # Congress in session; keep only the adapters a test sets up, so other seeded targets stay
    # quiet. The superuser stands in for the normalizer that writes core (rule 2).
    admin(
        db,
        "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
        " values (%s, 'federal', 'United States', 'us', 'America/New_York', 'Congress'),"
        " (%s, 'state', 'Oregon', 'or', 'America/Los_Angeles', 'Oregon Legislative Assembly')"
        " on conflict do nothing",
        (US, OR),
    )
    admin(
        db,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '119', '119th Congress', 'congress', true,"
        " '2025-01-03', '2027-01-03')",
        (US,),
    )
    admin(
        db,
        "delete from ingest.freshness_targets"
        " where adapter not in ('govinfo-billstatus', 'openstates')",
    )
    c = pg8000.dbapi.connect(
        host=HOST, database=db, user="kestrel_ingest", password="kestrel_ingest"
    )
    try:
        yield c
    finally:
        c.close()


def add_run(
    db: str,
    adapter: str,
    jid: str | None,
    status: str,
    started: datetime,
    error: str = "",
    kind: str = "live",
) -> None:
    errors = json.dumps([{"ref": "x", "error": error}] if error else [])
    admin(
        db,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at,"
        " errors, code_version) values (%s, %s, %s, %s, %s, %s, %s::jsonb, 't')",
        (adapter, jid, kind, status, started, started + timedelta(minutes=2), errors),
    )


@pytest.fixture
def post() -> FakePost:
    return FakePost()


@pytest.fixture
def channels(post: FakePost, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Channel]]:
    # The email channel goes through K-08's send_email in Resend mode, with its HTTP call routed
    # to the same fake as the push channels (K-16 retired K-13's own Resend client).
    monkeypatch.setenv("EMAIL_DRIVER", "resend")
    monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
    monkeypatch.setenv("EMAIL_FROM", "Kestrel <alerts@example.test>")
    monkeypatch.delenv("KESTREL_ENV", raising=False)

    def transport(url: str, headers: dict[str, str], body: bytes) -> email_client.HttpResult:
        try:
            return email_client.HttpResult(*post(url, headers, body))
        except SendError:
            return email_client.HttpResult(500, b'{"message":"try later"}')

    email_client.set_transport(transport)
    try:
        yield [
            NtfyChannel(NTFY, None, post),
            EmailChannel("team@example.test", email_client.send_email, sandbox=True),
        ]
    finally:
        email_client.set_transport(None)


def check(conn: Any, channels: list[Channel], at: datetime) -> dict[str, int]:
    return run_check(conn, channels, at, "https://kestrel.example.test/health")


def health_row(conn: Any, adapter: str) -> tuple[Any, ...]:
    cur = conn.cursor()
    cur.execute(
        "select status, stale_checks, lag, failed_runs_24h, recent_failures"
        " from ingest.adapter_health where adapter = %s",
        (adapter,),
    )
    row = cur.fetchone()
    conn.commit()
    return tuple(row)


def test_targets_are_seeded_for_every_live_adapter(db: str) -> None:
    c = pg8000.dbapi.connect(host=HOST, database=DB, user="kestrel_web", password="kestrel_web")
    try:
        cur = c.cursor()
        cur.execute(
            "select adapter, jurisdiction_id, extract(epoch from target)::int, in_session_only"
            " from ingest.freshness_targets where adapter <> 'bill-data' order by 1"
        )
        rows = cur.fetchall()
    finally:
        c.close()
    assert [tuple(r) for r in rows] == [
        ("ak-basis", "ocd-jurisdiction/country:us/state:ak/government", 300, True),  # K-136
        (
            "ak-governor-eo",
            "ocd-jurisdiction/country:us/state:ak/government",
            172800,
            False,
        ),  # K-568
        ("al-alison", "ocd-jurisdiction/country:us/state:al/government", 300, True),  # K-120
        (
            "al-governor-eo",
            "ocd-jurisdiction/country:us/state:al/government",
            172800,
            False,
        ),  # K-568
        ("ar-arkleg-bills", AR, 900, True),  # K-140
        (
            "ar-governor-eo",
            "ocd-jurisdiction/country:us/state:ar/government",
            172800,
            False,
        ),  # K-568
        (
            "az-governor-eo",
            "ocd-jurisdiction/country:us/state:az/government",
            172800,
            False,
        ),  # K-566
        ("az-legservice", "ocd-jurisdiction/country:us/state:az/government", 900, True),  # K-488
        ("bill-text", "", 1800, False),
        (
            "ca-governor-eo",
            "ocd-jurisdiction/country:us/state:ca/government",
            172800,
            False,
        ),  # K-568
        ("ca-leginfo", "ocd-jurisdiction/country:us/state:ca/government", 86400, True),  # K-109
        ("co-leg", "ocd-jurisdiction/country:us/state:co/government", 300, True),  # K-122
        ("ct-cga", "ocd-jurisdiction/country:us/state:ct/government", 3600, True),  # K-146
        ("ct-governor-eo", CT, 172800, False),  # K-569
        ("dc-council", "ocd-jurisdiction/country:us/district:dc/government", 900, True),  # K-516
        (
            "de-governor-eo",
            "ocd-jurisdiction/country:us/state:de/government",
            172800,
            False,
        ),  # K-566
        ("de-legis", "ocd-jurisdiction/country:us/state:de/government", 300, True),  # K-143
        ("federal-register-eo", US, 172800, False),  # K-60
        ("fl-flhouse", "ocd-jurisdiction/country:us/state:fl/government", 1800, True),  # K-128
        (
            "fl-governor-eo",
            "ocd-jurisdiction/country:us/state:fl/government",
            172800,
            False,
        ),  # K-566
        (
            "ga-governor-eo",
            "ocd-jurisdiction/country:us/state:ga/government",
            172800,
            False,
        ),  # K-566
        ("ga-legis", "ocd-jurisdiction/country:us/state:ga/government", 600, True),  # K-115
        ("govinfo-billstatus", US, 1800, True),
        ("hi-capitol", "ocd-jurisdiction/country:us/state:hi/government", 600, True),  # K-145
        ("hi-governor-eo", HI, 172800, False),  # K-569
        (
            "ia-governor-eo",
            "ocd-jurisdiction/country:us/state:ia/government",
            172800,
            False,
        ),  # K-570
        ("ia-legis", "ocd-jurisdiction/country:us/state:ia/government", 300, True),  # K-131
        ("id-legislature", "ocd-jurisdiction/country:us/state:id/government", 900, True),  # K-155
        ("il-ilga", "ocd-jurisdiction/country:us/state:il/government", 7200, True),  # K-154
        ("in-iga", "ocd-jurisdiction/country:us/state:in/government", 3600, True),  # K-127
        ("ks-kslegislature", "ocd-jurisdiction/country:us/state:ks/government", 300, True),  # K-123
        ("ky-lrc", "ocd-jurisdiction/country:us/state:ky/government", 900, True),  # K-125
        (
            "la-governor-eo",
            "ocd-jurisdiction/country:us/state:la/government",
            172800,
            False,
        ),  # K-570
        ("la-legis", "ocd-jurisdiction/country:us/state:la/government", 3600, True),  # K-134
        ("ma-malegislature-bills", MA, 300, True),  # K-121
        (
            "md-governor-eo",
            "ocd-jurisdiction/country:us/state:md/government",
            172800,
            False,
        ),  # K-570
        ("md-mgaleg", "ocd-jurisdiction/country:us/state:md/government", 300, True),  # K-118
        ("me-legislature", "ocd-jurisdiction/country:us/state:me/government", 300, True),  # K-139
        (
            "mi-governor-eo",
            "ocd-jurisdiction/country:us/state:mi/government",
            172800,
            False,
        ),  # K-566
        ("mi-legislature", "ocd-jurisdiction/country:us/state:mi/government", 300, True),  # K-111
        ("mn-revisor", "ocd-jurisdiction/country:us/state:mn/government", 3600, True),  # K-130
        (
            "mo-governor-eo",
            "ocd-jurisdiction/country:us/state:mo/government",
            172800,
            False,
        ),  # K-567
        ("mo-legislature", "ocd-jurisdiction/country:us/state:mo/government", 300, True),  # K-126
        ("ms-billstatus", "ocd-jurisdiction/country:us/state:ms/government", 300, True),  # K-124
        (
            "mt-governor-eo",
            "ocd-jurisdiction/country:us/state:mt/government",
            172800,
            False,
        ),  # K-169
        ("mt-legmt", "ocd-jurisdiction/country:us/state:mt/government", 900, True),  # K-141
        (
            "nc-governor-eo",
            "ocd-jurisdiction/country:us/state:nc/government",
            172800,
            False,
        ),  # K-567
        ("nc-ncleg", "ocd-jurisdiction/country:us/state:nc/government", 300, True),  # K-112
        ("nd-legis", "ocd-jurisdiction/country:us/state:nd/government", 300, True),  # K-144
        (
            "ne-governor-eo",
            "ocd-jurisdiction/country:us/state:ne/government",
            172800,
            False,
        ),  # K-169
        ("ne-legislature", "ocd-jurisdiction/country:us/state:ne/government", 900, True),  # K-148
        ("nh-gencourt", "ocd-jurisdiction/country:us/state:nh/government", 300, True),  # K-138
        (
            "nj-governor-eo",
            "ocd-jurisdiction/country:us/state:nj/government",
            172800,
            False,
        ),  # K-169
        ("nj-njleg-bills", "ocd-jurisdiction/country:us/state:nj/government", 900, True),  # K-762
        (
            "nm-governor-eo",
            "ocd-jurisdiction/country:us/state:nm/government",
            172800,
            False,
        ),  # K-570
        ("nm-nmlegis", "ocd-jurisdiction/country:us/state:nm/government", 1800, True),  # K-147
        (
            "nv-governor-eo",
            "ocd-jurisdiction/country:us/state:nv/government",
            172800,
            False,
        ),  # K-570
        ("nv-nelis", "ocd-jurisdiction/country:us/state:nv/government", 3600, True),  # K-135
        (
            "ny-governor-eo",
            "ocd-jurisdiction/country:us/state:ny/government",
            172800,
            False,
        ),  # K-567
        ("ny-nysenate", "ocd-jurisdiction/country:us/state:ny/government", 300, True),  # K-107
        ("oh-solar", "ocd-jurisdiction/country:us/state:oh/government", 300, True),  # K-114
        ("ok-okhouse", "ocd-jurisdiction/country:us/state:ok/government", 300, True),  # K-152
        ("openstates", OR, 21600, True),
        ("or-olis", OR, 300, True),  # K-119
        ("pa-palegis", "ocd-jurisdiction/country:us/state:pa/government", 3600, True),  # K-108
        ("pa-palegis-votes", "ocd-jurisdiction/country:us/state:pa/government", 300, True),
        (
            "pr-governor-eo",
            "ocd-jurisdiction/country:us/territory:pr/government",
            172800,
            False,
        ),  # K-568
        ("pr-sutra", "ocd-jurisdiction/country:us/territory:pr/government", 900, True),  # K-150
        ("ri-rilegislature", "ocd-jurisdiction/country:us/state:ri/government", 900, True),  # K-153
        (
            "sc-governor-eo",
            "ocd-jurisdiction/country:us/state:sc/government",
            172800,
            False,
        ),  # K-571
        ("sc-statehouse", "ocd-jurisdiction/country:us/state:sc/government", 600, True),  # K-133
        (
            "sd-governor-eo",
            "ocd-jurisdiction/country:us/state:sd/government",
            172800,
            False,
        ),  # K-169
        ("sd-legislature", "ocd-jurisdiction/country:us/state:sd/government", 300, True),  # K-142
        ("tx-tlo", "ocd-jurisdiction/country:us/state:tx/government", 3600, True),  # K-110
        ("us-code", US, 691200, False),  # K-561
        ("us-house-floor", US, 900, True),  # K-762 poller, 3 sweeps
        ("us-schedules", US, 900, True),  # K-113, K-762 poller
        ("us-senate-floor", US, 900, True),  # K-762 poller, 3 sweeps
        ("us-senate-press", US, 300, True),  # K-151
        ("us-votes", US, 900, True),  # 15 minutes since K-106
        (
            "ut-governor-eo",
            "ocd-jurisdiction/country:us/state:ut/government",
            172800,
            False,
        ),  # K-571
        ("ut-legislature", "ocd-jurisdiction/country:us/state:ut/government", 300, True),  # K-132
        (
            "va-governor-eo",
            "ocd-jurisdiction/country:us/state:va/government",
            172800,
            False,
        ),  # K-567
        ("va-lis", "ocd-jurisdiction/country:us/state:va/government", 300, True),  # K-116
        (
            "vt-governor-eo",
            "ocd-jurisdiction/country:us/state:vt/government",
            172800,
            False,
        ),  # K-571
        (
            "vt-legislature-milestones",
            "ocd-jurisdiction/country:us/state:vt/government",
            1800,
            True,
        ),  # K-156
        ("wa-governor-eo", "ocd-jurisdiction/country:us/state:wa/government", 172800, False),
        ("wa-ofm-fiscal-notes", "ocd-jurisdiction/country:us/state:wa/government", 172800, False),
        ("wa-rcw", "ocd-jurisdiction/country:us/state:wa/government", 691200, False),  # K-168
        ("wa-wslws", "ocd-jurisdiction/country:us/state:wa/government", 300, True),
        (
            "wi-governor-eo",
            "ocd-jurisdiction/country:us/state:wi/government",
            172800,
            False,
        ),  # K-567
        ("wi-legis", "ocd-jurisdiction/country:us/state:wi/government", 300, True),  # K-129
        (
            "wv-governor-eo",
            "ocd-jurisdiction/country:us/state:wv/government",
            172800,
            False,
        ),  # K-571
        ("wv-wvlegis", "ocd-jurisdiction/country:us/state:wv/government", 900, True),  # K-516
        ("wy-wyoleg", "ocd-jurisdiction/country:us/state:wy/government", 300, True),  # K-137
    ]


def incident_detail(conn: Any, adapter: str) -> dict[str, Any]:
    cur = conn.cursor()
    cur.execute("select detail from ingest.health_incidents where adapter = %s", (adapter,))
    return dict(cur.fetchone()[0])


def test_stopped_pipeline_alerts_once_and_recovers_once(
    db: str, conn: Any, post: FakePost, channels: list[Channel]
) -> None:
    add_run(db, "other", None, "succeeded", NOW - timedelta(minutes=14))
    # BILLSTATUS stopped: its last success was two hours ago, against a 30 minute target.
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW - timedelta(hours=2))

    # First miss: recorded, no alert yet (spec section 12: twice in a row).
    assert check(conn, channels, NOW)["opened"] == 0
    assert post.calls == []
    status, stale_checks, lag, *_ = health_row(conn, "govinfo-billstatus")
    assert (status, stale_checks) == ("stale", 1)
    assert lag == timedelta(minutes=88)

    # Second miss and a 17-minute pipeline gap: exactly one push and one email.
    counts = check(conn, channels, NOW + timedelta(minutes=5))
    assert counts["opened"] == 1 and counts["sent"] == 2
    assert len(post.to(NTFY)) == 1
    assert len(post.to(RESEND_URL)) == 1
    _, headers, body = post.to(NTFY)[0]
    assert headers["Title"] == "Kestrel major outage: ingestion stopped"
    assert "Last successful live run: 2026-11-20 17:48 UTC" in body.decode()
    assert incident_detail(conn, "govinfo-billstatus")["target"] == "30 min"
    assert "https://kestrel.example.test/health" in body.decode()
    _, headers, body = post.to(RESEND_URL)[0]
    email = json.loads(body)
    assert email["to"] == [RESEND_TEST_INBOX]  # test mode: never a real inbox
    assert email["subject"] == "Kestrel major outage: ingestion stopped"
    assert headers["Idempotency-Key"].startswith("kestrel-health-major-outage||")

    # Still stopped: no repeats, however many checks run.
    for minutes in (10, 15, 60, 300):
        assert check(conn, channels, NOW + timedelta(minutes=minutes))["sent"] == 0
    assert len(post.calls) == 2

    # The adapter runs again: one recovery notice per channel, then silence.
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW + timedelta(minutes=301))
    counts = check(conn, channels, NOW + timedelta(minutes=305))
    assert counts["closed"] == 1 and counts["sent"] == 0
    add_run(db, "other", None, "succeeded", NOW + timedelta(minutes=315))
    assert check(conn, channels, NOW + timedelta(minutes=320))["sent"] == 2
    assert post.to(NTFY)[-1][1]["Title"] == "Kestrel outage resolved"
    assert json.loads(post.to(RESEND_URL)[-1][2])["subject"] == "Kestrel outage resolved"
    assert health_row(conn, "govinfo-billstatus")[:2] == ("ok", 0)
    assert check(conn, channels, NOW + timedelta(minutes=325))["sent"] == 0
    assert len(post.calls) == 4


def test_one_late_check_then_recovery_sends_nothing(
    db: str, conn: Any, post: FakePost, channels: list[Channel]
) -> None:
    add_run(db, "other", None, "succeeded", NOW - timedelta(minutes=14))
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW - timedelta(minutes=40))
    check(conn, channels, NOW)
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW + timedelta(minutes=1))
    counts = check(conn, channels, NOW + timedelta(minutes=5))
    assert counts["opened"] == counts["closed"] == counts["sent"] == 0
    assert post.calls == []


def test_stopped_pipeline_alerts_but_keeps_last_error_in_incident(
    db: str, conn: Any, post: FakePost, channels: list[Channel]
) -> None:
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW - timedelta(minutes=25))
    add_run(db, "govinfo-billstatus", US, "failed", NOW - timedelta(minutes=20), "HTTP 503")
    add_run(db, "govinfo-billstatus", US, "failed", NOW - timedelta(minutes=10), "HTTP 502")
    counts = check(conn, channels, NOW)
    assert counts["opened"] == 1 and counts["sent"] == 2
    _, headers, body = post.to(NTFY)[0]
    assert headers["Title"] == "Kestrel major outage: ingestion stopped"
    detail = incident_detail(conn, "govinfo-billstatus")
    assert detail["reason"] == "failing" and detail["last_error"] == "HTTP 502"
    assert "HTTP" not in body.decode()
    status, _, _, failed_24h, recent = health_row(conn, "govinfo-billstatus")
    assert (status, failed_24h) == ("failing", 2)
    # The public snapshot names the failed runs but holds no error text.
    assert [r["status"] for r in recent] == ["failed", "failed"]
    assert "HTTP" not in json.dumps(recent)


def test_single_failing_source_with_live_pipeline_stays_silent(
    db: str, conn: Any, post: FakePost, channels: list[Channel]
) -> None:
    for minutes in (20, 10):
        add_run(db, "govinfo-billstatus", US, "failed", NOW - timedelta(minutes=minutes))
    add_run(db, "other", None, "succeeded", NOW - timedelta(minutes=3))
    counts = check(conn, channels, NOW)
    assert counts["opened"] == 1 and counts["sent"] == 0
    assert incident_detail(conn, "govinfo-billstatus")["reason"] == "failing"
    assert not post.calls


def test_out_of_session_target_does_not_alert(
    db: str, conn: Any, post: FakePost, channels: list[Channel]
) -> None:
    # Oregon has no current session, so its 6 hour in-session target does not apply.
    add_run(db, "openstates", OR, "succeeded", NOW - timedelta(days=3))
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW - timedelta(minutes=5))
    for minutes in (0, 5, 10):
        check(conn, channels, NOW + timedelta(minutes=minutes))
    assert post.calls == []
    assert health_row(conn, "openstates")[0] == "out_of_session"


def test_a_failed_send_is_retried_on_that_channel_only(
    db: str, conn: Any, post: FakePost, channels: list[Channel]
) -> None:
    add_run(db, "other", None, "succeeded", NOW - timedelta(minutes=14))
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW - timedelta(hours=2))
    check(conn, channels, NOW)
    post.fail.add(RESEND_URL)
    counts = check(conn, channels, NOW + timedelta(minutes=5))
    assert (counts["sent"], counts["send_failed"]) == (1, 1)
    post.fail.clear()
    counts = check(conn, channels, NOW + timedelta(minutes=10))
    assert (counts["sent"], counts["send_failed"]) == (1, 0)
    assert len(post.to(NTFY)) == 1 and len(post.to(RESEND_URL)) == 1


def test_web_role_reads_the_snapshot_but_not_incidents(db: str, conn: Any) -> None:
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW - timedelta(minutes=5))
    check(conn, [], NOW)
    web = pg8000.dbapi.connect(host=HOST, database=db, user="kestrel_web", password="kestrel_web")
    try:
        cur = web.cursor()
        cur.execute("select count(*) from ingest.adapter_health")
        assert cur.fetchone()[0] >= 1
        with pytest.raises(pg8000.dbapi.DatabaseError, match="permission denied"):
            cur.execute("select count(*) from ingest.health_incidents")
        web.rollback()
        with pytest.raises(pg8000.dbapi.DatabaseError, match="permission denied"):
            cur.execute("update ingest.adapter_health set status = 'ok'")
    finally:
        web.close()


def test_channels_come_from_the_environment() -> None:
    post = FakePost()
    assert channels_from_env({}, post) == []
    found = channels_from_env(
        {
            "HEALTH_NTFY_URL": NTFY,
            "HEALTH_DISCORD_WEBHOOK_URL": "https://discord.example.test/api/webhooks/1/x",
            "HEALTH_ALERT_EMAIL_TO": "team@example.test",
            "RESEND_API_KEY": "re_test_key",
            "EMAIL_FROM": "Kestrel <alerts@example.test>",
        },
        post,
    )
    assert [type(c) for c in found] == [NtfyChannel, DiscordChannel, EmailChannel]
    email = found[2]
    assert isinstance(email, EmailChannel) and email.send_email is email_client.send_email
    assert email.sandbox  # KESTREL_ENV is not production


def test_discord_message_has_no_mentions() -> None:
    post = FakePost()
    from kestrel_ingest.health.notify import Notice

    DiscordChannel("https://discord.example.test/hook", post).send(
        Notice("alert", "Subject @everyone", "Body", "k")
    )
    payload = json.loads(post.calls[0][2])
    assert payload["allowed_mentions"] == {"parse": []}
    assert payload["content"].startswith("**Subject @everyone**")


# --- Bill data per jurisdiction (K-222, decision 0303) -------------------------------------------


def test_bill_data_targets_cover_every_jurisdiction() -> None:
    from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id

    c = pg8000.dbapi.connect(host=HOST, database=DB, user="kestrel_web", password="kestrel_web")
    try:
        cur = c.cursor()
        cur.execute(
            "select jurisdiction_id, extract(epoch from target)::int, in_session_only"
            " from ingest.freshness_targets where adapter = 'bill-data'"
        )
        rows = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
    finally:
        c.close()
    expected = {jurisdiction_id(j) for j in BY_ABBR.values()} | {US}
    assert len(expected) == 53  # 50 states, DC, Puerto Rico, Congress
    assert rows == {j: (172800, False) for j in expected}


def bill_data_target(db: str, jid: str = OR) -> None:
    admin(
        db,
        "insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only)"
        " values ('bill-data', %s, interval '2 days', false) on conflict do nothing",
        (jid,),
    )


def add_bill(db: str, jid: str, number: int, last_action_on: Any) -> None:
    admin(
        db,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '2025-2026', '2025-26', 'biennium', true) on conflict do nothing",
        (jid,),
    )
    admin(
        db,
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at, last_action_on)"
        " select %s, id, 'HB', %s, 'HB ' || %s, 't', 'introduced', '\\x00', now(), %s"
        " from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (jid, number, str(number), last_action_on, jid),
    )


def oregon_in_session(db: str) -> None:
    admin(
        db,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026R1', '2026 Regular', 'regular', false,"
        " '2026-11-01', '2026-12-31')",
        (OR,),
    )


def test_a_bulk_load_is_not_a_fetch(
    db: str, conn: Any, post: FakePost, channels: list[Channel]
) -> None:
    # Oregon is out of session, and its only recent run read the Open States dump: no source
    # fetched from the legislature, so it alerts anyway (the October 2026 gap).
    bill_data_target(db)
    add_run(db, "openstates", OR, "succeeded", NOW - timedelta(hours=1), kind="backfill")
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW - timedelta(minutes=5))
    check(conn, channels, NOW)
    alerting: list[str] = []
    counts = run_check(conn, channels, NOW + timedelta(minutes=5), "", alerting)
    assert counts["opened"] == 1 and counts["alerting"] == 1
    assert alerting == ["bill-data (OR): stale"]
    assert health_row(conn, "bill-data")[:2] == ("stale", 2)
    assert post.calls == []
    detail = incident_detail(conn, "bill-data")
    assert detail["label"] == "bill-data (OR)" and detail["reason"] == "stale"
    assert detail["last_success"] == "never"


def test_a_first_load_is_a_fetch_and_out_of_session_is_checked(
    db: str, conn: Any, post: FakePost, channels: list[Channel]
) -> None:
    bill_data_target(db)
    add_run(db, "or-olis", OR, "succeeded", NOW - timedelta(days=1), kind="backfill")
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW - timedelta(minutes=5))
    for minutes in (0, 5):
        check(conn, channels, NOW + timedelta(minutes=minutes))
    assert health_row(conn, "bill-data")[:2] == ("ok", 0)
    assert post.calls == []
    # Three days later, still out of session and with no new fetch: stale.
    later = NOW + timedelta(days=3)
    add_run(db, "govinfo-billstatus", US, "succeeded", later - timedelta(minutes=5))
    check(conn, channels, later)
    status, stale_checks, lag, *_ = health_row(conn, "bill-data")
    assert (status, stale_checks) == ("stale", 1)
    assert lag == timedelta(days=2) - timedelta(minutes=2)  # 4 days less 2 min, against 2 days


def test_in_session_with_no_new_action_alerts_despite_a_future_effective_date(
    db: str, conn: Any, post: FakePost, channels: list[Channel]
) -> None:
    bill_data_target(db)
    oregon_in_session(db)
    for adapter, jid in (("or-olis", OR), ("openstates", OR), ("govinfo-billstatus", US)):
        add_run(db, adapter, jid, "succeeded", NOW - timedelta(minutes=10))
    add_bill(db, OR, 1000, NOW.date() - timedelta(days=20))
    add_bill(db, OR, 1001, "2028-07-01")  # an effective date: never counts as new
    check(conn, channels, NOW)
    counts = check(conn, channels, NOW + timedelta(minutes=5))
    assert counts["opened"] == 1
    status, _, lag, *_ = health_row(conn, "bill-data")
    assert status == "stale" and lag == timedelta(days=6)
    detail = incident_detail(conn, "bill-data")
    assert detail["newest_action"] == str(NOW.date() - timedelta(days=20))
    assert detail["quiet"] is True
    assert post.calls == []
    # A new action closes the source incident silently.
    add_bill(db, OR, 1002, NOW.date() - timedelta(days=1))
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW + timedelta(minutes=8))
    counts = check(conn, channels, NOW + timedelta(minutes=10))
    assert counts["closed"] == 1 and counts["alerting"] == 0
    assert health_row(conn, "bill-data")[:2] == ("ok", 0)
    assert post.calls == []


# Frozen before K-790 so the optimized queries can be checked against the original results.
OLD_SNAPSHOT_SQL = """
with p as (select %s::timestamptz as now, %s::int as recent),
live as (
  select adapter, coalesce(jurisdiction_id, '') as jurisdiction_id, status, started_at,
         finished_at, errors
  from ingest.runs where kind = 'live' and adapter <> 'worker-deploy'  -- its own rule (0497)
), agg as (
  select adapter, jurisdiction_id,
         max(finished_at) filter (where status = 'succeeded') as last_success,
         max(started_at) as last_started,
         count(*) filter (where status in ('failed', 'partial')
                            and started_at > (select now from p) - interval '24 hours')::int
           as failed_runs_24h
  from live group by 1, 2
), keys as (
  select adapter, jurisdiction_id from agg
  union select adapter, jurisdiction_id from ingest.freshness_targets
  where adapter <> 'bill-data'  -- its own query (decision 0303)
)
select k.adapter, k.jurisdiction_id, t.target, coalesce(t.in_session_only, false),
       exists (
         select 1 from core.sessions s join core.jurisdictions j on j.id = s.jurisdiction_id
         where s.jurisdiction_id = k.jurisdiction_id
           and s.start_date <= ((select now from p) at time zone j.timezone)::date
           and (s.end_date is null
                or s.end_date >= ((select now from p) at time zone j.timezone)::date)
           -- a session with a dated regular child counts only through its children (decision 0107)
           and not exists (select 1 from core.sessions c
                           where c.parent_id = s.id and c.kind = 'regular'
                             and c.start_date is not null)
       ) as in_session,
       a.last_success, a.last_started, coalesce(a.failed_runs_24h, 0),
       (select coalesce(array_agg(x.status order by x.started_at desc), '{}')
          from (select status, started_at from live l
                where l.adapter = k.adapter and l.jurisdiction_id = k.jurisdiction_id
                  and l.status <> 'running'
                order by started_at desc limit 2) x) as last_two,
       (select coalesce(jsonb_agg(jsonb_build_object('started_at', f.started_at,
                                                     'finished_at', f.finished_at,
                                                     'status', f.status)
                                  order by f.started_at desc), '[]'::jsonb)
          from (select status, started_at, finished_at from live l
                where l.adapter = k.adapter and l.jurisdiction_id = k.jurisdiction_id
                  and l.status in ('failed', 'partial')
                  and l.started_at > (select now from p) - interval '24 hours'
                order by started_at desc limit (select recent from p)) f) as recent_failures,
       (select l.errors -> 0 ->> 'error' from live l
          where l.adapter = k.adapter and l.jurisdiction_id = k.jurisdiction_id
            and l.status in ('failed', 'partial') and jsonb_array_length(l.errors) > 0
          order by started_at desc limit 1) as last_error,
       coalesce(h.stale_checks, 0)
from keys k
left join agg a using (adapter, jurisdiction_id)
left join ingest.freshness_targets t using (adapter, jurisdiction_id)
left join ingest.adapter_health h using (adapter, jurisdiction_id)
order by 1, 2
"""

OLD_BILL_DATA_SQL = """
with p as (select %s::timestamptz as now, %s::text[] as sources),
j as (
  select t.jurisdiction_id as id, t.target,
         ((select now from p) at time zone coalesce(jj.timezone, 'UTC'))::date as today
  from ingest.freshness_targets t
  left join core.jurisdictions jj on jj.id = t.jurisdiction_id
  where t.adapter = 'bill-data'
), fetches as (
  -- A fetch from the legislature: any run of a bill source, first loads included, except
  -- Open States backfills, which read the bulk dump (decision 0303).
  select r.jurisdiction_id, r.status, r.started_at, r.finished_at from ingest.runs r, p
  where r.jurisdiction_id in (select id from j)
    and (r.adapter = any(p.sources) or (r.adapter = 'openstates' and r.kind = 'live'))
    and r.kind in ('live', 'backfill')
)
select j.id, j.target, j.today,
       exists (
         select 1 from core.sessions s where s.jurisdiction_id = j.id
           and s.start_date <= j.today and (s.end_date is null or s.end_date >= j.today)
           and not exists (select 1 from core.sessions c
                           where c.parent_id = s.id and c.kind = 'regular'
                             and c.start_date is not null)
       ) as in_session,
       (select max(f.finished_at) from fetches f
          where f.jurisdiction_id = j.id and f.status in ('succeeded', 'partial')
            and f.finished_at <= (select now from p)) as last_fetch,
       (select max(f.started_at) from fetches f where f.jurisdiction_id = j.id) as last_started,
       -- Dated on or before the jurisdiction's own today: an effective date or a scheduled
       -- hearing never makes a state look current.
       (select max(b.last_action_on) from core.bills b
          where b.jurisdiction_id = j.id and b.last_action_on <= j.today) as newest_action,
       coalesce((select h.stale_checks from ingest.adapter_health h
                 where h.adapter = 'bill-data' and h.jurisdiction_id = j.id), 0)
from j order by 1
"""


def test_health_queries_match_original_run_history(db: str, conn: Any) -> None:
    for jid in (OR, US, MA, CT):
        bill_data_target(db, jid)  # CT has no runs.
    admin(
        db,
        "insert into ingest.freshness_targets (adapter, target)"
        " values ('target-only', interval '1 hour')",
    )
    admin(
        db,
        "insert into ingest.runs (adapter, kind, status, started_at, code_version)"
        " values ('global', 'live', 'running', %s, 't'),"
        " ('worker-deploy', 'live', 'running', %s, 't')",
        (NOW, NOW),
    )
    # The empty jurisdiction and NULL share a key. The last error predates the window.
    add_run(db, "global", None, "failed", NOW - timedelta(hours=25), "old error")
    add_run(db, "global", "", "failed", NOW - timedelta(hours=24))
    add_run(db, "global", "", "partial", NOW - timedelta(hours=1))
    add_run(db, "global", "", "failed", NOW - timedelta(minutes=10))
    add_run(db, "global", None, "failed", NOW - timedelta(minutes=5))
    add_run(db, "global", "", "failed", NOW - timedelta(minutes=3), "ignored", "backfill")

    add_run(db, "openstates", OR, "succeeded", NOW - timedelta(hours=3))
    add_run(db, "openstates", OR, "failed", NOW - timedelta(hours=2), "timeout")
    add_run(db, "openstates", OR, "partial", NOW - timedelta(hours=1))
    add_run(db, "openstates", OR, "succeeded", NOW - timedelta(minutes=5), kind="backfill")
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW - timedelta(minutes=8), kind="backfill")
    add_run(
        db, "ma-malegislature-bills", MA, "succeeded", NOW - timedelta(minutes=6), kind="backfill"
    )
    # This run started most recently but finishes a minute after NOW.
    add_run(db, "govinfo-billstatus", US, "succeeded", NOW - timedelta(minutes=1))

    cur = conn.cursor()
    for original, current, params, new_params in (
        (OLD_SNAPSHOT_SQL, SNAPSHOT_SQL, (NOW, 2), (NOW, 2)),
        (
            OLD_BILL_DATA_SQL,
            BILL_DATA_SQL,
            (NOW, ["govinfo-billstatus", "ma-malegislature-bills"]),
            (NOW, bill_sources()),
        ),
    ):
        cur.execute(original, params)
        columns = cur.description
        rows = cur.fetchall()
        cur.execute(current, new_params)
        assert cur.description == columns
        assert cur.fetchall() == rows
