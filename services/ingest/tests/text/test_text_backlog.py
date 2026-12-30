"""The scheduled text backlog (decision 0221), on HB 1128 (2025-26).

* Every live version with a URL and no text, and no open or dead job, is queued.
* Current-session bills with a recent action come first (6), then the current session (7),
  then older sessions (8); within one, the latest action, then the latest version.
* A site holds at most `per_host` open jobs, counting the ones already queued.
* A site that answers with a bot challenge is never queued.
* A pending job queued lower than its tier is raised.
"""

from __future__ import annotations

from typing import Any

from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text.backfill import backlog, queue_tiered, raise_open

from .test_text_jobs import _load_bill, _rows, _versions


def _fresh(conn: Any, store: LocalRawStore, last_action: str) -> dict[str, str]:
    _load_bill(conn, store)
    # The live run queued every version; close those jobs (the normalizer deletes no jobs).
    _rows(conn, "update ingest.jobs set status = 'done' where kind = 'fetch_text' returning id")
    _rows(conn, f"update core.bills set last_action_on = {last_action} returning id")
    return _versions(conn)


def _newest_first(conn: Any) -> list[str]:
    return [
        str(i)
        for (i,) in _rows(
            conn,
            "select v.id from core.bill_versions v where v.text_object_key is null"
            " and v.removed_at is null and v.url is not null order by v.ordinal desc, v.id",
        )
    ]


def test_queues_every_version_without_text_in_order(conn: Any, store: LocalRawStore) -> None:
    versions = _fresh(conn, store, "current_date")
    due = backlog(conn)
    assert [v for v, _ in due] == _newest_first(conn)
    assert len(due) == len(versions)
    # 2025-26 is Washington's current session and the bill moved today.
    assert {p for _, p in due} == {6}
    assert queue_tiered(conn, due) == len(due)
    assert backlog(conn) == []  # each version holds one open job
    queued = _rows(
        conn,
        "select payload ->> 'version_id', priority from ingest.jobs where kind = 'fetch_text'"
        " and status = 'pending' order by id",
    )
    assert [(v, p) for v, p in queued] == due


def test_an_older_action_is_tier_seven(conn: Any, store: LocalRawStore) -> None:
    _fresh(conn, store, "current_date - 200")
    assert {p for _, p in backlog(conn)} == {7}


def test_a_site_holds_at_most_per_host_open_jobs(conn: Any, store: LocalRawStore) -> None:
    _fresh(conn, store, "current_date")
    order = _newest_first(conn)
    first = backlog(conn, per_host=2)
    assert [v for v, _ in first] == order[:2]
    queue_tiered(conn, first)
    # Two are open, so the site has no room until they finish.
    assert backlog(conn, per_host=2) == []
    _rows(conn, "update ingest.jobs set status = 'done' where status = 'pending' returning id")
    # Done jobs leave the text missing in this test, so the same two come back first.
    assert [v for v, _ in backlog(conn, per_host=2)] == order[:2]


def test_dead_jobs_and_unreachable_sites_are_skipped(conn: Any, store: LocalRawStore) -> None:
    _fresh(conn, store, "current_date")
    dead, blocked, *rest = _newest_first(conn)
    queue_tiered(conn, [(dead, 6)])
    _rows(conn, "update ingest.jobs set status = 'dead' where status = 'pending' returning id")
    _rows(
        conn,
        "update core.bill_versions set url = 'https://leginfo.legislature.ca.gov/x.pdf'"
        " where id = %s returning id",
        (blocked,),
    )
    assert [v for v, _ in backlog(conn)] == rest


def test_a_pending_job_is_raised_to_its_tier(conn: Any, store: LocalRawStore) -> None:
    _fresh(conn, store, "current_date")
    low, high, *_ = _newest_first(conn)
    queue_tiered(conn, [(low, 8), (high, 5)])
    assert raise_open(conn) == 1
    assert sorted(
        _rows(
            conn,
            "select payload ->> 'version_id', priority from ingest.jobs where kind = 'fetch_text'"
            " and status = 'pending'",
        )
    ) == sorted([(low, 6), (high, 5)])


def test_a_site_that_did_not_answer_is_queued_again_a_day_later(
    conn: Any, store: LocalRawStore
) -> None:
    """K-210 (decision 0293): a job that died because the site never answered blocks its version
    for a day, then the backlog tries it again; any other dead job blocks it for good."""
    _fresh(conn, store, "current_date")
    silent, other, *rest = _newest_first(conn)
    queue_tiered(conn, [(silent, 6), (other, 6)])
    _rows(
        conn,
        "update ingest.jobs set status = 'dead', finished_at = now(), last_error = case"
        " when payload ->> 'version_id' = %s then 'PermanentJobError: https://x/a.pdf:"
        " site not answering (URLError: <urlopen error timed out>)'"
        " else 'RuntimeError: HTTP 500' end where status = 'pending' returning id",
        (silent,),
    )
    assert [v for v, _ in backlog(conn)] == rest
    _rows(conn, "update ingest.jobs set finished_at = now() - interval '25 hours' returning id")
    assert sorted(v for v, _ in backlog(conn)) == sorted([silent, *rest])
