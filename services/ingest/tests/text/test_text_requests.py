"""Readers' text requests (decision 0221), on HB 1128 (2025-26).

* `promote` raises a version's pending text job to priority 1, or queues one, and does nothing
  for a version with text, a removed one, one on a site that answers with a bot challenge, or one
  whose text job died.
* A reader's request for a comparison a workspace queued at a lower priority raises it.
* A comparison holds both versions while it is computed and skips a removed one.
* A request pass fetches the requested version ahead of the backlog and leaves the rest queued.
* A bot challenge fails the job for good; an unreachable site is never asked.
"""

from __future__ import annotations

import json
import socket
import ssl
import urllib.error
from typing import Any

import pytest
from kestrel_ingest.http import Response
from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.text import requests
from kestrel_ingest.text.fetch import bot_challenge, diff_pair, fetch_text
from kestrel_ingest.text.hosts import no_answer

from .conftest import FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions


def _text_job(conn: Any, version_id: str) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select priority, status from ingest.jobs where kind = 'fetch_text' and dedupe_key = %s",
        (f"fetch_text:{version_id}",),
    )


def _request(conn: Any, version_id: str) -> None:
    _rows(
        conn,
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " values ('text_request', %s::jsonb, %s, 1) on conflict do nothing returning id",
        (json.dumps({"version_id": version_id}), f"text_request:{version_id}"),
    )


def test_promote_outcomes(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    v = _versions(conn)
    a, b, c = v["1128"], v["1128-S"], v["1128-S2"]
    # The live run queued every version at 5.
    assert _text_job(conn, a) == [(5, "pending")]
    assert requests.promote(conn, a) == "raised"
    assert _text_job(conn, a) == [(1, "pending")]
    assert requests.promote(conn, a) == "running"  # already at 1: nothing to do

    _rows(
        conn,
        "update ingest.jobs set status = 'done' where dedupe_key = %s returning id",
        (f"fetch_text:{b}",),
    )
    assert requests.promote(conn, b) == "queued"
    assert sorted(_text_job(conn, b)) == [(1, "pending"), (5, "done")]

    _rows(
        conn,
        "update core.bill_versions set url = 'https://leginfo.legislature.ca.gov/x.pdf'"
        " where id = %s returning id",
        (c,),
    )
    assert requests.promote(conn, c) == "skipped"
    assert requests.promote(conn, "00000000-0000-0000-0000-000000000000") == "skipped"
    _rows(
        conn, "update core.bill_versions set text_object_key = 'k' where id = %s returning id", (a,)
    )
    assert requests.promote(conn, a) == "has_text"


def test_a_dead_text_job_is_not_fetched_again(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    a = _versions(conn)["1128"]
    _rows(
        conn,
        "update ingest.jobs set status = 'dead' where dedupe_key = %s returning id",
        (f"fetch_text:{a}",),
    )
    assert requests.promote(conn, a) == "dead"
    assert _text_job(conn, a) == [(5, "dead")]
    # --retry-dead queues it again; a reader's request then raises that job.
    _rows(
        conn,
        "insert into ingest.jobs (kind, payload, dedupe_key) values ('fetch_text', %s::jsonb, %s)"
        " returning id",
        (json.dumps({"version_id": a}), f"fetch_text:{a}"),
    )
    assert requests.promote(conn, a) == "raised"


def _diff_job(conn: Any, a: str, b: str) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select priority, status from ingest.jobs where kind = 'diff_versions' and dedupe_key = %s",
        (f"diff_versions:{a}:{b}",),
    )


def test_a_reader_raises_a_workspace_comparison(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    v = _versions(conn)
    a, c = v["1128"], v["1128-S2"]
    # A workspace asked first, at its own priority (decision 0050).
    _rows(
        conn,
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " values ('diff_versions', %s::jsonb, %s, 3) returning id",
        (json.dumps({"from": a, "to": c}), f"diff_versions:{a}:{c}"),
    )
    _rows(
        conn,
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " values ('text_request', %s::jsonb, %s, 1) returning id",
        (json.dumps({"from": a, "to": c}), f"text_request:diff:{a}:{c}"),
    )
    counts = requests.run(conn, store, FixtureFetcher(), seconds=0)
    assert counts["diff_raised"] == 1
    # Raised, then run in the same pass; neither version has text, so nothing is stored.
    assert _diff_job(conn, a, c) == [(1, "done")]
    assert requests.promote_diff(conn, c, a) == "queued"
    assert requests.promote_diff(conn, c, a) == "running"


def test_a_comparison_skips_a_removed_version(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    v = _versions(conn)
    a, c = v["1128"], v["1128-S2"]
    _rows(
        conn,
        "update core.bill_versions set text_object_key = 'k', removed_at = now()"
        " where id = any(%s::uuid[]) returning id",
        ([a, c],),
    )
    assert diff_pair(conn, store, a, c) is False


def test_a_request_is_fetched_ahead_of_the_backlog(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    v = _versions(conn)
    wanted = v["1128-S2"]
    _request(conn, wanted)
    fetcher = FixtureFetcher()
    counts = requests.run(conn, store, fetcher, seconds=0)
    assert counts["raised"] == 1 and counts["request_done"] == 1
    # Only the requested version was fetched; the others wait at priority 5.
    assert len(fetcher.requests) == 1 and fetcher.requests[0].endswith("1128-S2.pdf")
    assert _rows(
        conn, "select text_object_key is not null from core.bill_versions where id = %s", (wanted,)
    ) == [(True,)]
    left = _rows(
        conn,
        "select priority, status from ingest.jobs where kind = 'fetch_text' and dedupe_key <> %s",
        (f"fetch_text:{wanted}",),
    )
    assert left and {r for r in left} == {(5, "pending")}
    assert _rows(
        conn, "select status from ingest.runs where adapter = 'bill-text' order by id desc limit 1"
    ) == [("succeeded",)]


CHALLENGE = b'<html><script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>'


def test_a_bot_challenge_fails_for_good(conn: Any, store: LocalRawStore) -> None:
    assert bot_challenge(Response("u", 403, "text/html", CHALLENGE))
    assert not bot_challenge(Response("u", 403, "text/html", b"forbidden"))
    assert not bot_challenge(Response("u", 200, "text/html", CHALLENGE))

    _load_bill(conn, store)
    version = _versions(conn)["1128"]

    class Challenged(FixtureFetcher):
        def get(self, url: str) -> Response:
            self.requests.append(url)
            return Response(url, 403, "text/html", CHALLENGE)

    run_id = start_run(conn, "bill-text", None, "live")
    fetcher = Challenged()
    with pytest.raises(PermanentJobError, match="bot challenge"):
        fetch_text(conn, store, fetcher, run_id, version)
    assert len(fetcher.requests) == 1

    _rows(
        conn,
        "update core.bill_versions set url = 'https://leginfo.legislature.ca.gov/x.pdf'"
        " where id = %s returning id",
        (version,),
    )
    with pytest.raises(PermanentJobError, match="bot challenge"):
        fetch_text(conn, store, fetcher, run_id, version)
    assert len(fetcher.requests) == 1  # never asked


# --- K-210 (decision 0293): a site that does not answer ------------------------------------------


def test_what_counts_as_no_answer() -> None:
    assert no_answer(urllib.error.URLError(TimeoutError("timed out")))
    assert no_answer(urllib.error.URLError("timed out"))
    assert no_answer(urllib.error.URLError(ConnectionRefusedError(61, "refused")))
    assert no_answer(urllib.error.URLError(socket.gaierror(8, "nodename nor servname")))
    assert no_answer(TimeoutError("timed out")) and no_answer(ConnectionResetError())
    # An answer Kestrel cannot use is not silence.
    assert not no_answer(urllib.error.URLError(ssl.SSLCertVerificationError(1, "bad cert")))
    assert not no_answer(ValueError("not a PDF"))


class Silent(FixtureFetcher):
    """A site whose connection times out, as www.wvlegislature.gov did in November 2026."""

    def get(self, url: str) -> Response:
        self.requests.append(url)
        raise urllib.error.URLError(TimeoutError("timed out"))


def _job(conn: Any, version_id: str) -> tuple[Any, ...]:
    rows = _rows(
        conn,
        "select status, attempts, last_error, run_after > now() + interval '50 minutes'"
        " from ingest.jobs where kind = 'fetch_text' and dedupe_key = %s"
        " and status <> 'done' order by id desc limit 1",
        (f"fetch_text:{version_id}",),
    )
    return rows[0]


def test_a_site_that_does_not_answer_is_held_and_its_job_dies_on_the_second_try(
    conn: Any, store: LocalRawStore
) -> None:
    _load_bill(conn, store)
    v = _versions(conn)
    wanted, other = v["1128-S2"], v["1128"]
    _request(conn, wanted)
    fetcher = Silent()
    counts = requests.run(conn, store, fetcher, seconds=0)
    assert counts["raised"] == 1 and counts["fetch_pending"] == 1
    assert len(fetcher.requests) == 1
    status, attempts, error, _ = _job(conn, wanted)
    assert (status, attempts) == ("pending", 1)
    assert "SiteNotAnswering" in error and "site not answering" in error
    # Every other fetch from the site waits an hour, with the reason the page reads.
    status, attempts, error, held = _job(conn, other)
    assert (status, attempts, held) == ("pending", 0, True)
    assert error.startswith("site not answering: held for 60 minutes")

    # The second try fails for good: no third request, no six tries.
    _rows(
        conn,
        "update ingest.jobs set run_after = now() where dedupe_key = %s and status = 'pending'"
        " returning id",
        (f"fetch_text:{wanted}",),
    )
    counts = requests.run(conn, store, fetcher, seconds=0)
    assert counts["fetch_dead"] == 1 and len(fetcher.requests) == 2
    status, attempts, error, _ = _job(conn, wanted)
    assert (status, attempts) == ("dead", 2)
    assert error.startswith("PermanentJobError: ") and "site not answering" in error
