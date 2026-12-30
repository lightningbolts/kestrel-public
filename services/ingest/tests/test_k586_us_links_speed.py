"""U.S. Code link extraction stays linear on a long omnibus section, and the `links` command
commits each batch (K-586, decision 0615).

The old extractor scanned every cite for every amending verb and sliced the text up to each one,
so a 1 MB section took minutes and a 4 MB one took hours inside one open transaction.
"""

from __future__ import annotations

import time
from typing import Any

import pytest
from kestrel_ingest.statutes import store
from kestrel_ingest.statutes.us_links import _overlaps, links_in

UNIT = (
    "Section 101 of title 5, United States Code, is amended by striking 'x'. See 42 U.S.C. 1983"
    " and section 552(b)(3) of title 5. "
)


def test_a_long_omnibus_section_is_read_in_linear_time() -> None:
    body = UNIT * 8000  # about 1 MB; the old extractor took minutes on this
    started = time.perf_counter()
    got = links_in(body)
    elapsed = time.perf_counter() - started
    assert got == [("5 U.S.C. 101", "amends")]
    assert elapsed < 5, f"links_in took {elapsed:.1f}s on {len(body)} characters"


def test_only_a_cite_within_the_gap_is_the_subject_of_the_verb() -> None:
    near = "Section 101 of title 5, United States Code, is amended."
    far = "Section 102 of title 5, United States Code, " + "x " * 200 + "is amended."
    assert links_in(near) == [("5 U.S.C. 101", "amends")]
    assert links_in(far) == []


def test_overlaps_checks_the_neighbours_of_sorted_disjoint_spans() -> None:
    taken = [(0, 10), (20, 30), (40, 50)]
    assert _overlaps((5, 6), taken)
    assert _overlaps((9, 21), taken)
    assert _overlaps((29, 31), taken)
    assert _overlaps((45, 60), taken)
    assert not _overlaps((10, 20), taken)
    assert not _overlaps((30, 40), taken)
    assert not _overlaps((50, 70), taken)
    assert not _overlaps((0, 5), [])


class _Cursor:
    """Answers the version list, then one section batch per version (K-591's query shape). Since
    K-1050 the list carries each version's bill, text hash and sections revision, and every other
    statement (the recorded-versions check and writes) answers nothing."""

    def __init__(self, batches: list[list[tuple[str, str, str, str, int]]]) -> None:
        self.batches = batches
        self.versions = [(batch[0][1], batch[0][2], None, 0) for batch in batches]
        self.rowcount = 0
        self._rows: list[Any] = []

    def execute(self, sql: str, args: Any = None) -> None:
        self.rowcount = 0
        self._rows = []
        if sql.startswith("select v.id"):
            self._rows = self.versions
        elif sql.startswith("select s.id"):
            self._rows = self.batches.pop(0) if self.batches else []

    def fetchall(self) -> list[Any]:
        return self._rows

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None


class _Conn:
    def __init__(self, batches: list[list[tuple[str, str, str, str, int]]]) -> None:
        self.cur = _Cursor(batches)
        self.commits = 0

    def cursor(self) -> _Cursor:
        return self.cur

    def commit(self) -> None:
        self.commits += 1


def _batches() -> list[list[tuple[str, str, str, str, int]]]:
    body = "Section 101 of title 5, United States Code, is amended."
    return [
        [
            (
                "00000000-0000-0000-0000-000000000001",
                "00000000-0000-0000-0000-0000000000a1",
                "b",
                body,
                1,
            )
        ],
        [
            (
                "00000000-0000-0000-0000-000000000002",
                "00000000-0000-0000-0000-0000000000a2",
                "b",
                body,
                1,
            )
        ],
    ]


@pytest.fixture(autouse=True)
def _one_version_per_walk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "_US_VERSIONS", 1)


def test_the_links_command_commits_after_the_orphan_delete_and_each_batch() -> None:
    conn = _Conn(_batches())
    store.refresh_links(conn, store.US, commit_batches=True)
    assert conn.commits == 3  # the orphan delete, then two batches


def test_a_caller_that_owns_the_transaction_gets_no_commit() -> None:
    conn = _Conn(_batches())
    store.refresh_links(conn, store.US)
    assert conn.commits == 0


def test_a_full_batch_reads_on_within_the_same_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    # K-591: one walk pages on (version_id, ordinal) until a batch comes back short or empty.
    monkeypatch.setattr(store, "_US_VERSIONS", 50)
    monkeypatch.setattr(store, "_US_BATCH", 1)
    conn = _Conn(_batches())
    store.refresh_links(conn, store.US, commit_batches=True)
    assert conn.commits == 3  # the orphan delete, then both batches of the one walk
    assert conn.cur.batches == []
