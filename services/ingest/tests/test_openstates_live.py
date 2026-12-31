"""Open States live runs (K-06): raw payload first, events recorded, change detection, the
cursor, and the 6-hour and daily schedule.

The scraper image writes `os`; these tests start from the K-03 fixture rows in `os` (built in
the exact column formats of the 2026-11 schema dump) and a stand-in scrape output directory.
The fixtures are Washington rows, which exercise the pickup code; the scheduled runner itself
never runs Washington (decision 0014), which the last test checks.
The scrape output is stored as bytes and never parsed, so its content does not matter here.
No test runs the scraper or calls a live source (rule 14).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.live import (
    NOT_RUN,
    is_baseline,
    is_due,
    live_state,
    main,
    pack_scrape,
)
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_os_live_test"
FIXTURES = Path(__file__).parent / "fixtures" / "openstates"
WA = JURISDICTIONS["wa"]
HB_1000_2025 = "ocd-bill/04e6cd37-d514-522f-96bf-cad400d7fb7c"
WA_HOUSE = "ocd-organization/ec08757b-8259-5b9a-9f94-7b1a4c0a67b5"


def connect(user: str, database: str = SCRATCH) -> Any:
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    return pg8000.dbapi.connect(host=HOST, database=database, user=user, password=user)


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def execute(sql: str, *params: Any) -> list[tuple[Any, ...]]:
    conn = connect("kestrel")
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
        conn.commit()
        return rows
    finally:
        conn.close()


@pytest.fixture(scope="module")
def db() -> Iterator[None]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    owner = connect("kestrel")
    try:
        cur = owner.cursor()
        cur.execute((FIXTURES / "os_tables.sql").read_text())
        rows = json.loads((FIXTURES / "os_rows.json").read_text())
        for table, records in rows.items():
            cur.execute(
                f"insert into os.{table} select * from json_populate_recordset(null::os.{table},"
                " %s::json)",
                (json.dumps(records),),
            )
        owner.commit()
    finally:
        owner.close()
    yield
    scratch_dbs.release(SCRATCH)


@pytest.fixture(scope="module")
def scrape_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("scrape") / "wa"
    path.mkdir()
    (path / "jurisdiction_wa.json").write_text('{"name": "Washington"}')
    (path / "bill_hb1000.json").write_text('{"identifier": "HB 1000"}')
    return path


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> LocalRawStore:
    return LocalRawStore(tmp_path_factory.mktemp("raw"))


def run_live(store: LocalRawStore, scrape_dir: Path) -> dict[str, Any]:
    # Production reads os and writes core as kestrel_normalizer (the scraper grants it select).
    source, target = connect("kestrel_normalizer"), connect("kestrel_normalizer")
    source.autocommit = True
    try:
        return live_state(source, target, WA, store, scrape_dir)
    finally:
        source.close()
        target.close()


def events_of(run_id: int) -> list[str]:
    return sorted(
        r[0] for r in execute("select type from core.bill_events where run_id = %s", run_id)
    )


@pytest.fixture(scope="module")
def first(db: None, store: LocalRawStore, scrape_dir: Path) -> dict[str, Any]:
    return run_live(store, scrape_dir)


def test_pack_is_deterministic(scrape_dir: Path) -> None:
    body, fetched_at = pack_scrape(scrape_dir)
    os.utime(scrape_dir / "bill_hb1000.json")  # a new mtime alone changes nothing in the pack
    assert pack_scrape(scrape_dir)[0] == body
    assert fetched_at.tzinfo is not None


def test_first_live_run_writes_bills_and_records_events(first: dict[str, Any]) -> None:
    # The K-03 fixtures hold one unreadable bill ('HB 12A'): logged, the rest committed.
    assert first["status"] == "partial", first
    assert (first["errors"], first.get("commit_errors", 0)) == (1, 0)
    ((errors,),) = execute("select errors from ingest.runs where id = %s", first["run_id"])
    assert [e["reason"] for e in errors] == ["not a Washington bill id: 'HB 12A'"]
    ((bills,),) = execute("select count(*) from core.bills where jurisdiction_id = %s", WA.id)
    assert bills > 0 and first["inserted"] == bills
    ((kind, status),) = execute(
        "select kind, status from ingest.runs where id = %s", first["run_id"]
    )
    assert (kind, status) == ("live", "partial")
    types = events_of(first["run_id"])
    # A live run records events, unlike the backfill (rule 5 applies to backfills only).
    assert types.count("bill.introduced") == bills
    assert "action.added" in types and "vote.recorded" in types
    assert first["events"] == len(types)


def cursor_value() -> dict[str, Any]:
    ((value,),) = execute(
        "select cursor from ingest.cursors where adapter = 'openstates' and jurisdiction_id = %s",
        WA.id,
    )
    return value if isinstance(value, dict) else json.loads(value)


def hb_1000_versions() -> list[tuple[Any, ...]]:
    return execute(
        "select v.version_label, v.url from core.bill_versions v"
        " join core.bill_source_ids s on s.bill_id = v.bill_id"
        " where s.source = 'openstates' and s.source_key = %s and v.removed_at is null"
        " order by v.ordinal",
        HB_1000_2025,
    )


def test_the_first_run_stores_versions_without_announcing_them(first: dict[str, Any]) -> None:
    """Decision 0057: versions reach core after a state's first runs, so until the cursor says
    they are seeded a run stores them with no version.added event."""
    assert hb_1000_versions() == [
        (
            "Original Bill",
            "https://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House%20Bills/1000.pdf",
        )
    ]
    assert "version.added" not in events_of(first["run_id"])
    assert cursor_value().get("versions_seeded") is True


def test_raw_payload_is_stored_first(
    first: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    ((raw_id, source, media, sha, key),) = execute(
        "select id, source, media_type, sha256, object_key from ingest.raw_objects"
        " where run_id = %s",
        first["run_id"],
    )
    body, _ = pack_scrape(scrape_dir)
    assert (source, media) == ("openstates", "application/gzip")
    assert bytes(sha) == hashlib.sha256(body).digest()
    assert store.get(key) == body
    pointers = execute(
        "select distinct raw_object_id from core.bills where jurisdiction_id = %s", WA.id
    )
    assert pointers == [(raw_id,)]


def test_second_run_without_changes_writes_nothing(
    first: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    before = execute("select id, changed_at from core.bills order by id")
    again = run_live(store, scrape_dir)
    assert again["status"] == "succeeded"
    assert again["os_changed_bills"] == 0 and again.get("bills", 0) == 0
    assert events_of(again["run_id"]) == []
    assert execute("select id, changed_at from core.bills order by id") == before


def test_a_legislator_loaded_later_reaches_an_unchanged_roll_call(
    first: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    """Decision 0053: nothing changed upstream, so the live run reads no bill, but casts with
    no person still link to a legislator imported since, with party from the role."""
    before = execute("select id, changed_at from core.bills order by id")
    unlinked = execute(
        "select p.voter_id, p.voter_name from os.opencivicdata_personvote p"
        " join core.votes v on v.source_key = p.vote_event_id"
        " join core.vote_casts c on c.vote_id = v.id and c.name_raw = p.voter_name"
        " where c.person_id is null and p.voter_id is not null limit 1"
    )
    assert unlinked, "the fixture needs an unlinked cast with an OCD id"
    ocd, name = unlinked[0]
    (pid,) = execute(
        "insert into core.people (ocd_person_id, full_name, sort_name) values (%s, %s, %s)"
        " returning id",
        ocd,
        name,
        name,
    )[0]
    for chamber in ("wa-lower", "wa-upper"):
        execute(
            "insert into core.person_roles (person_id, chamber_id, party, start_date)"
            " values (%s, %s, 'Democratic', '2020-01-01')",
            pid,
            chamber,
        )
    again = run_live(store, scrape_dir)
    assert again.get("bills", 0) == 0 and again["casts_relinked"] >= 1
    assert events_of(again["run_id"]) == []
    rows = execute("select party_at_vote from core.vote_casts where person_id = %s", pid)
    assert rows and all(r[0] == "Democratic" for r in rows)
    assert execute("select id, changed_at from core.bills order by id") == before


def test_a_changed_bill_writes_exactly_its_new_action(
    first: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    # What an Open States import does when a new action appears: a new billaction row, and
    # the bill's updated_at moves.
    execute(
        "insert into os.opencivicdata_billaction (id, description, date, classification,"
        ' "order", bill_id, organization_id) values (gen_random_uuid(),'
        " 'Placed on second reading by Rules Committee.', '2025-03-03', '{}', 9, %s, %s)",
        HB_1000_2025,
        WA_HOUSE,
    )
    execute("update os.opencivicdata_bill set updated_at = now() where id = %s", HB_1000_2025)
    run = run_live(store, scrape_dir)
    assert run["status"] == "succeeded", run
    assert (run["os_changed_bills"], run["bills"], run["updated"]) == (1, 1, 1)
    assert events_of(run["run_id"]) == ["action.added"]
    # The cursor moved past the change: the next run reads nothing.
    assert run_live(store, scrape_dir)["os_changed_bills"] == 0


def test_a_new_version_after_seeding_is_news(
    first: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    """Once versions are seeded, a version the source adds records version.added and queues
    its text fetch."""
    version = "0f6c2f1e-6a1b-4c3d-9e8f-0000000000aa"
    url = "https://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House%20Bills/1000-S.pdf"
    execute(
        "insert into os.opencivicdata_billversion (id, note, date, extras, bill_id,"
        " classification) values (%s, 'Substitute Bill', '2025-02-20', '{}', %s, '')",
        version,
        HB_1000_2025,
    )
    execute(
        "insert into os.opencivicdata_billversionlink (id, media_type, url, version_id)"
        " values (gen_random_uuid(), 'application/pdf', %s, %s)",
        url,
        version,
    )
    execute("update os.opencivicdata_bill set updated_at = now() where id = %s", HB_1000_2025)
    run = run_live(store, scrape_dir)
    assert run["status"] == "succeeded", run
    assert events_of(run["run_id"]) == ["version.added"]
    assert [v[1] for v in hb_1000_versions()][-1] == url
    ((jobs,),) = execute(
        "select count(*) from ingest.jobs j join core.bill_versions v"
        " on j.payload ->> 'version_id' = v.id::text where j.kind = 'fetch_text' and v.url = %s",
        url,
    )
    assert jobs == 1


def test_stored_bills_get_their_versions_in_a_silent_seed_run(
    first: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    """Decision 0057: a state whose bills core stored before versions were read. Nothing changed
    upstream, so the live run reads no bill; a second run, logged as a backfill, gives the
    stored bills their versions with no events, and marks the cursor seeded."""
    expected = hb_1000_versions()
    execute(
        "delete from core.bill_versions where bill_id in (select bill_id from"
        " core.bill_source_ids where source = 'openstates' and source_key = %s)",
        HB_1000_2025,
    )
    execute(
        "update core.bill_source_ids set content_hash = decode('00', 'hex')"
        " where source = 'openstates' and source_key = %s",
        HB_1000_2025,
    )
    value = {k: v for k, v in cursor_value().items() if k != "versions_seeded"}
    execute(
        "update ingest.cursors set cursor = %s::jsonb"
        " where adapter = 'openstates' and jurisdiction_id = %s",
        json.dumps(value),
        WA.id,
    )
    (before,) = execute("select max(id) from ingest.runs")
    run = run_live(store, scrape_dir)
    assert run["os_changed_bills"] == 0 and run.get("bills", 0) == 0
    assert run["versions_seeded_bills"] == 1, run
    assert hb_1000_versions() == expected
    seeds = execute(
        "select id, kind from ingest.runs where id > %s and id <> %s and adapter = 'openstates'",
        before[0],
        run["run_id"],
    )
    assert [k for _, k in seeds] == ["backfill"]
    assert events_of(run["run_id"]) == [] and events_of(seeds[0][0]) == []
    assert cursor_value().get("versions_seeded") is True
    # The seed is a backfill, so the committer queued each version's text job at the bill's
    # backlog tier (decision 0312); the run's own top-up finds them queued already.
    jobs = execute(
        "select j.priority from ingest.jobs j join core.bill_versions v"
        " on j.payload ->> 'version_id' = v.id::text"
        " join core.bill_source_ids s on s.bill_id = v.bill_id"
        " where j.kind = 'fetch_text' and j.status = 'pending'"
        " and s.source = 'openstates' and s.source_key = %s",
        HB_1000_2025,
    )
    assert len(jobs) == len(expected) and all(6 <= p <= 8 for (p,) in jobs), jobs
    # Seeded: the next run reads nothing and starts no seed run.
    again = run_live(store, scrape_dir)
    assert again["os_changed_bills"] == 0 and "versions_seeded_bills" not in again
    ((runs,),) = execute("select count(*) from ingest.runs where id > %s", before[0])
    assert runs == 3


def test_a_re_keyed_roll_call_is_not_news_and_a_new_one_is(
    first: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    """Decision 0043: an Open States import gives each new object a random id, so a second os
    database (the dump, then the live one) names the same bill and roll call differently. The
    re-keyed roll call records nothing; a genuinely new roll call still records its event."""
    old_bill, new_bill = HB_1000_2025, "ocd-bill/11111111-2222-4333-8444-555555555555"
    old_vote, new_vote = (
        "ocd-vote/e15c88de-bef3-57f0-a54c-315971e6ba24",
        "ocd-vote/66666666-7777-4888-9999-000000000000",
    )
    third = "ocd-vote/aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    live_votes = "select count(*) from core.votes where removed_at is null and source_key = any(%s)"
    count_bills = "select count(*) from core.bills where identifier = 'HB 1000'"
    ((bills,),) = execute(count_bills)
    ((before,),) = execute(
        "select count(*) from core.votes where removed_at is null and bill_id is not null"
    )
    ((vote_row,),) = execute("select id from core.votes where source_key = %s", old_vote)
    # The same bill and roll call under the ids a second import would give them.
    execute("update os.opencivicdata_bill set id = %s where id = %s", new_bill, old_bill)
    execute(
        "update os.opencivicdata_billaction set bill_id = %s where bill_id = %s", new_bill, old_bill
    )
    execute(
        "update os.opencivicdata_voteevent set bill_id = %s where bill_id = %s", new_bill, old_bill
    )
    execute("update os.opencivicdata_voteevent set id = %s where id = %s", new_vote, old_vote)
    execute(
        "update os.opencivicdata_votecount set vote_event_id = %s where vote_event_id = %s",
        new_vote,
        old_vote,
    )
    execute(
        "update os.opencivicdata_personvote set vote_event_id = %s where vote_event_id = %s",
        new_vote,
        old_vote,
    )
    # And one roll call that is new.
    execute(
        "insert into os.opencivicdata_voteevent (created_at, updated_at, extras, id, identifier,"
        " motion_text, motion_classification, start_date, result, bill_id,"
        ' legislative_session_id, organization_id, "order")'
        " select now(), now(), '{}', %s, '', 'Third Reading', '{passage}', '2025-03-10',"
        " 'pass', %s, legislative_session_id, %s, 9 from os.opencivicdata_bill where id = %s",
        third,
        new_bill,
        WA_HOUSE,
        new_bill,
    )
    execute(
        "insert into os.opencivicdata_votecount (id, option, value, vote_event_id) values"
        " (gen_random_uuid(), 'yes', 60, %s), (gen_random_uuid(), 'no', 38, %s)",
        third,
        third,
    )
    execute("update os.opencivicdata_voteevent set updated_at = now() where bill_id = %s", new_bill)
    execute("update os.opencivicdata_bill set updated_at = now() where id = %s", new_bill)

    run = run_live(store, scrape_dir)
    assert run["status"] == "succeeded", run
    assert (run["bills"], run.get("inserted", 0)) == (1, 0)
    assert events_of(run["run_id"]) == ["vote.recorded"]
    ((payload,),) = execute("select payload from core.bill_events where run_id = %s", run["run_id"])
    assert payload["motion"] == "Third Reading"
    # The stored roll call took its new key: same row, nothing removed, one roll call added.
    assert execute("select id from core.votes where source_key = %s", new_vote) == [(vote_row,)]
    assert execute(live_votes, [new_vote, third]) == [(2,)]
    ((after,),) = execute(
        "select count(*) from core.votes where removed_at is null and bill_id is not null"
    )
    assert after == before + 1
    assert execute(count_bills) == [(bills,)]  # the re-keyed bill matched by identity


def test_the_first_run_after_the_dump_backfill_is_a_silent_baseline(
    first: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    """Decision 0043: a state whose history the K-03 backfill loaded has no live cursor until
    its first live run. That run writes like a backfill, with no events (rule 5), and saves the
    cursor; the run after it is live again."""
    execute(
        "delete from ingest.cursors where adapter = 'openstates' and jurisdiction_id = %s", WA.id
    )
    execute(
        "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version, status)"
        " values ('openstates', %s, 'backfill', 'test', 'succeeded')",
        WA.id,
    )
    # Something the dump lacked, which a live run would announce.
    execute(
        "insert into os.opencivicdata_billaction (id, description, date, classification,"
        ' "order", bill_id, organization_id) select gen_random_uuid(),'
        " 'Referred to Appropriations.', '2025-03-04', '{}', 10, id, %s"
        " from os.opencivicdata_bill where identifier = 'SB 5001'",
        WA_HOUSE,
    )
    execute("update os.opencivicdata_bill set updated_at = now() where identifier = 'SB 5001'")
    baseline = run_live(store, scrape_dir)
    assert baseline["baseline"] == 1 and baseline["updated"] == 1, baseline
    ((kind,),) = execute("select kind from ingest.runs where id = %s", baseline["run_id"])
    assert kind == "backfill"
    assert events_of(baseline["run_id"]) == [] and baseline["events"] == 0
    # The cursor is saved, so the next run is live and finds nothing new.
    after = run_live(store, scrape_dir)
    assert "baseline" not in after and after["os_changed_bills"] == 0
    ((kind,),) = execute("select kind from ingest.runs where id = %s", after["run_id"])
    assert kind == "live"


def test_schedule_is_6_hours_in_session_and_daily_out(first: dict[str, Any]) -> None:
    conn = connect("kestrel_normalizer")
    try:
        ((last,),) = execute(
            "select max(started_at) from ingest.runs where adapter = 'openstates'"
            " and jurisdiction_id = %s and kind = 'live'",
            WA.id,
        )
        # The fixture sessions ended in 2026; on 2026-11-20 Washington is out of session.
        out = datetime(2026, 11, 20, 18, tzinfo=UTC)
        execute(
            "update ingest.runs set started_at = %s where adapter = 'openstates' and kind = 'live'",
            out - timedelta(hours=7),
        )
        assert not is_due(conn, WA, out)
        assert is_due(conn, WA, out + timedelta(hours=18))
        # In session (the 2025-2026 biennium, 2025-02-01): every 6 hours.
        inside = datetime(2025, 2, 1, 18, tzinfo=UTC)
        execute(
            "update ingest.runs set started_at = %s where adapter = 'openstates' and kind = 'live'",
            inside - timedelta(hours=7),
        )
        assert is_due(conn, WA, inside)
        assert not is_due(conn, WA, inside - timedelta(hours=3))
        assert last is not None
    finally:
        conn.close()


@pytest.mark.parametrize("command", ["due", "run"])
def test_washington_is_never_run_live(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    # Refused before any connection: Washington's robots.txt disallows the scraper's hosts, and
    # the fast adapter is the only live Washington source (decision 0014).
    assert "wa" in NOT_RUN
    with pytest.raises(SystemExit) as exit_:
        main([command, "--state", "WA", "--scrape-dir", "/nonexistent"])
    assert exit_.value.code == 2
    assert "not run live" in capsys.readouterr().err


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_the_cron_table_runs_oregon_and_not_washington() -> None:
    """Since decision 0043 cron starts every state through scheduled-all.sh, which always runs
    Oregon (bills votes) and never Washington (tests/test_worker_jobs.py runs it)."""
    root = Path(__file__).parents[3]
    lines = [
        line
        for line in (root / "infra" / "cron" / "crontab").read_text().splitlines()
        if not line.startswith("#") and "infra/openstates/" in line
    ]
    assert len(lines) == 1
    assert "flock -n -o " in lines[0]
    assert "/srv/kestrel/infra/openstates/scheduled-all.sh >>" in lines[0]
    dispatcher = (root / "infra" / "openstates" / "scheduled-all.sh").read_text()
    assert 'OREGON="or bills votes"' in dispatcher
    assert '"wa ' not in dispatcher


@pytest.mark.parametrize("abbr", ["dc", "in", "ny", "va"])
def test_a_keyed_state_first_live_run_is_a_silent_baseline_too(
    first: dict[str, Any], abbr: str
) -> None:
    """Decision 0045: New York and Virginia start live runs only once their key is on the
    worker, and DC and Indiana only once robots.txt allows them. The baseline rule of decision
    0043 holds for them as for any state: no live cursor plus a finished backfill run means the
    first run writes no events."""
    j = JURISDICTIONS[abbr]
    conn = connect("kestrel_normalizer")
    try:
        assert not is_baseline(conn, j, Cursor())  # no history loaded: a live run, as before
        execute(
            "insert into ingest.runs (adapter, jurisdiction_id, kind, code_version, status)"
            " values ('openstates', %s, 'backfill', 'test', 'succeeded')",
            j.id,
        )
        assert is_baseline(conn, j, Cursor())
        assert not is_baseline(conn, j, Cursor({"updated_at": "2026-12-01T00:00:00+00:00"}))
    finally:
        conn.close()


def bill_sponsors_of(key: str) -> list[tuple[Any, ...]]:
    return execute(
        "select s.name_raw, s.kind, s.person_id is not null from core.bill_sponsors s"
        " join core.bill_source_ids i on i.bill_id = s.bill_id"
        " where i.source = 'openstates' and i.source_key = %s order by s.ordinal",
        key,
    )


def test_stored_bills_get_sponsors_quietly_and_later_members_link(
    first: dict[str, Any], store: LocalRawStore, scrape_dir: Path
) -> None:
    """Decision 0102: a bill stored before the reader read sponsorships, unchanged upstream,
    gets its sponsors in a silent seed run. A member imported later reaches the stored rows
    with no bill read: by Open States person id, or by a name only one member has."""
    ocd = "ocd-person/00000000-0000-0000-0000-00000000d102"
    # A stored bill whose os id still exists (another test re-keys HB 1000 in os).
    ((key,),) = execute(
        "select i.source_key from core.bill_source_ids i join os.opencivicdata_bill b"
        " on b.id = i.source_key where i.source = 'openstates' order by b.identifier limit 1"
    )
    for name, primary, person in (("Sponsorly", True, ocd), ("Cosignwell", False, None)):
        execute(
            'insert into os.opencivicdata_billsponsorship (id, name, entity_type, "primary",'
            " classification, bill_id, organization_id, person_id)"
            " values (gen_random_uuid(), %s, 'person', %s, %s, %s, %s, %s)",
            name,
            primary,
            "primary" if primary else "cosponsor",
            key,
            WA_HOUSE,
            person,
        )
    execute(
        "delete from core.bill_sponsors where bill_id in (select bill_id from"
        " core.bill_source_ids where source = 'openstates' and source_key = %s)",
        key,
    )
    value = {k: v for k, v in cursor_value().items() if k != "sponsors_seeded"}
    execute(
        "update ingest.cursors set cursor = %s::jsonb"
        " where adapter = 'openstates' and jurisdiction_id = %s",
        json.dumps(value),
        WA.id,
    )
    (before,) = execute("select max(id) from ingest.runs")
    run = run_live(store, scrape_dir)
    assert run["os_changed_bills"] == 0 and run.get("bills", 0) == 0
    assert run["sponsors_seeded_bills"] == 1, run
    assert bill_sponsors_of(key) == [
        ("Sponsorly", "primary", False),
        ("Cosignwell", "cosponsor", False),
    ]
    seeds = execute(
        "select id from ingest.runs where id > %s and id <> %s and adapter = 'openstates'",
        before[0],
        run["run_id"],
    )
    assert len(seeds) == 1 and events_of(seeds[0][0]) == [] and events_of(run["run_id"]) == []
    assert cursor_value().get("sponsors_seeded") is True

    # Both members are imported after the bill was stored; nothing changes upstream.
    members = (("Sam Sponsorly", "Sponsorly", ocd), ("Kim Cosignwell", "Cosignwell", None))
    for full, family, person in members:
        (pid,) = execute(
            "insert into core.people (ocd_person_id, full_name, family_name, sort_name)"
            " values (%s, %s, %s, %s) returning id",
            person,
            full,
            family,
            full,
        )[0]
        execute(
            "insert into core.person_roles (person_id, chamber_id, party, start_date)"
            " values (%s, 'wa-lower', 'Democratic', '2020-01-01')",
            pid,
        )
    changed = execute("select id, changed_at from core.bills order by id")
    again = run_live(store, scrape_dir)
    assert again.get("bills", 0) == 0 and again["sponsors_relinked"] == 2, again
    assert "sponsors_seeded_bills" not in again
    assert bill_sponsors_of(key) == [
        ("Sponsorly", "primary", True),
        ("Cosignwell", "cosponsor", True),
    ]
    assert events_of(again["run_id"]) == []
    assert execute("select id, changed_at from core.bills order by id") == changed
