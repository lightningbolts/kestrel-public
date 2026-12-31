"""K-370 (decision 0440): Tennessee's text hosts on the unreachable list.

capitol.tn.gov and its www and wapp hosts end their robots.txt with `User-agent: *` /
`Disallow: /` (decisions 0420 and 0429), so a Tennessee version queues no text job, the backlog
queues none, the fleet names robots.txt as the reason, and the web helper marks the site blocked.
Split from K-368, whose Indiana half waits. No test calls the network.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.snapshot import BillSnapshot, VersionSnap
from kestrel_ingest.text import backfill
from kestrel_ingest.text.hosts import no_text_job, robots_disallowed, unreachable
from wa_wslws.conftest import conn, scratch_db  # noqa: F401  (pytest fixtures)

TN = "ocd-jurisdiction/country:us/state:tn/government"
TN_URL = "https://www.capitol.tn.gov/Bills/114/Bill/HB0001.pdf"
HOSTS = ("capitol.tn.gov", "www.capitol.tn.gov", "wapp.capitol.tn.gov")


def _rows(db: Any, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return rows


def test_tennessee_text_hosts_are_unreachable() -> None:
    for host in HOSTS:
        url = f"https://{host}/Bills/114/Bill/HB0001.pdf"
        assert unreachable(url) and robots_disallowed(url) and no_text_job(url)
    assert not unreachable("https://www.tn.gov/x.pdf")


def test_a_tennessee_version_is_never_queued(conn: Any) -> None:  # noqa: F811
    ensure_state(conn, "tn")
    _rows(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '114', '114', 'regular', true) on conflict do nothing returning id",
        (TN,),
    )
    run_id = start_run(conn, "openstates", TN, "live")
    snap = BillSnapshot(
        source="openstates",
        source_key="tn/114/HB1",
        jurisdiction_id=TN,
        session_identifier="114",
        bill_type="HB",
        base_number=1,
        identifier="HB 1",
        origin_chamber_id="tn-lower",
        title="HB 1",
        versions=(
            VersionSnap(
                source_version_key="HB0001",
                version_label="Introduced",
                url=TN_URL,
                media_type="application/pdf",
            ),
        ),
    )
    # A live commit queues a fetch_text job for each new version it may read (the committer).
    commit_snapshot(conn, snap, run_id=run_id, run_kind="live", raw_object_id=None, timezone="UTC")
    finish_run(conn, run_id, "succeeded", {}, [])
    [(vid,)] = _rows(conn, "select id from core.bill_versions where url = %s", (TN_URL,))
    assert vid is not None
    assert _rows(conn, "select count(*) from ingest.jobs where kind = 'fetch_text'") == [(0,)]
    # Nor does the hourly backlog queue it.
    assert backfill.backlog(conn, jurisdiction=TN) == []
    conn.commit()


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "apps/web/lib/blockedSites.ts").exists(),
    reason="open-core mode: requires blockedSites.ts",
)
def test_the_web_list_names_the_tennessee_hosts() -> None:
    text = (Path(__file__).resolve().parents[3] / "apps/web/lib/blockedSites.ts").read_text()
    [tn] = re.findall(r'abbr: "tn",\s*textHosts: \[([^\]]*)\]', text)
    assert set(re.findall(r'"([^"]+)"', tn)) == set(HOSTS)
