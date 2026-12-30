"""K-252: a worker job does not run while the database is behind its code (decision 0328).

On 2026-11-28 the archbox fast-forwarded to K-225 at 23:40 UTC, the Arkansas bill runner started
at 23:45, and the deploy applied K-225's migration at 23:51: all 69 bills failed with `column
s.entity does not exist`. The adapter's SQL was right for the schema in this repo, so the
adapter tests (which run on a database built from the migrations) passed. What failed was code
running ahead of its migrations.

The database tests run against scratch copies of the migrated database (KESTREL_DB_NAME): one
at the head, one whose recorded revision is moved back to the one before, and one with K-225's
column removed, which reproduces the production error through the Arkansas runner itself.
"""

from __future__ import annotations

import os
from datetime import date
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest import schema_guard
from kestrel_ingest.adapters.ar_arkleg.bills_live import run_bills
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws.conftest import HOST, connect

from fast import test_k140_ar_bills_db as ar

VERSIONS = schema_guard.versions_dir()


def test_the_versions_directory_is_found_from_the_checkout() -> None:
    assert VERSIONS is not None and (VERSIONS / "k225_legislator_links.py").exists()


def test_the_graph_has_one_head() -> None:
    assert VERSIONS is not None
    graph = schema_guard.revisions(VERSIONS)
    assert len(schema_guard.heads(graph)) == 1
    assert graph["k225_legislator_links"] == ("k222_bill_data_freshness",)
    assert graph["k181_merge_heads"] == ("k175_coverage", "k180_vote_key_prefix")


GRAPH = {"a": (), "b": ("a",), "c": ("b",), "x": ("a",), "m": ("c", "x"), "d": ("m",)}


@pytest.mark.parametrize(
    ("applied", "missing"),
    [
        (["d"], set()),  # at the head
        (["m"], {"d"}),  # one behind
        (["c"], {"d"}),  # behind, on one side of a merge
        (["k999_newer"], set()),  # ahead of this code: a deploy is rolling out
        ([], {"d"}),  # no revision recorded
    ],
)
def test_behind(applied: list[str], missing: set[str]) -> None:
    assert schema_guard.behind(GRAPH, applied) == missing


def test_no_versions_directory_lets_the_job_run() -> None:
    assert schema_guard.check(object(), None) is None


def test_no_database_url_lets_the_job_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KESTREL_NORMALIZER_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert schema_guard.main([]) == 0


# --- against the migrated database -------------------------------------------------------------


def superuser(name: str) -> pg8000.dbapi.Connection:
    return pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")


def as_superuser(name: str, sql: str) -> None:
    c = superuser(name)
    try:
        c.cursor().execute(sql)
        c.commit()
    finally:
        c.close()


def guard(name: str) -> int:
    url = f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{name}"
    os.environ["KESTREL_NORMALIZER_DATABASE_URL"] = url
    try:
        return schema_guard.main([], connect=lambda _url: connect(name))
    finally:
        del os.environ["KESTREL_NORMALIZER_DATABASE_URL"]


def test_the_worker_role_reads_the_revision(conn: Any) -> None:
    assert VERSIONS is not None
    head = schema_guard.heads(schema_guard.revisions(VERSIONS))
    assert set(schema_guard.database_revisions(conn)) == head


def test_a_database_at_the_head_runs_the_job(scratch_db: str) -> None:
    assert guard(scratch_db) == 0


def test_a_database_behind_the_code_skips_the_job(
    scratch_db: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert VERSIONS is not None
    graph = schema_guard.revisions(VERSIONS)
    (head,) = schema_guard.heads(graph)
    (parent,) = graph[head]
    as_superuser(scratch_db, f"update public.alembic_version set version_num = '{parent}'")
    assert guard(scratch_db) == schema_guard.SKIP
    out = capsys.readouterr().out
    assert parent in out and head in out


def test_code_ahead_of_its_migration_fails_the_arkansas_run(
    scratch_db: str, store: LocalRawStore
) -> None:
    """The production failure, reproduced: K-225's column missing, the record of K-225 gone, and
    the Arkansas runner's bills each fail on `s.entity`. The guard would have skipped this run."""
    c = connect(scratch_db)
    try:
        ar.seed(c, store)  # Open States' copies, written while the schema is current
        as_superuser(
            scratch_db,
            "drop index core.bill_sponsors_unlinked;"
            " alter table core.bill_sponsors drop column entity;"
            " update public.alembic_version set version_num = 'k222_bill_data_freshness'",
        )
        assert guard(scratch_db) == schema_guard.SKIP
        result = run_bills(c, ar.site(date(2025, 2, 11)), store, now=ar.MORNING)
    finally:
        c.close()
    assert result is not None and result.errors
    assert all("s.entity does not exist" in e["error"] for e in result.errors)
