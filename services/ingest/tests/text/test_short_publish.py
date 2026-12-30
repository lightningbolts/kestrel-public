"""A text publish holds its locks only for its writes, and no diff runs for hours (K-200,
decision 0286).

On 2026-11-28 two `fetch_text` workers sat idle in transaction for 1 h 26 min and 13 min while
they diffed New York's A3004 and S4000, holding a lock on `core.bill_versions` that a deploy's
migration waited on until it failed. The diffs are now computed before the publish transaction
opens, and a diff of a long, reprinted bill is bounded.
"""

from __future__ import annotations

import random
import re
import time
from typing import Any

from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.text import diff as text_diff
from kestrel_ingest.text import fetch
from wa_wslws.conftest import connect

from .conftest import FixtureFetcher
from .test_text_jobs import THREE, _load_bill, _rows, _versions

# --- the diff is bounded -----------------------------------------------------------------------


def _bill(pages: int, seed: int = 1) -> list[str]:
    """Lines of a long synthetic bill: about ten words a line, forty lines a page."""
    rng = random.Random(seed)
    vocab = [f"w{i}" for i in range(3000)] + ["the", "of", "and", "to", "shall", "(a)"] * 50
    return [" ".join(rng.choice(vocab) for _ in range(10)) for _ in range(pages * 40)]


def _reprint(lines: list[str], seed: int = 2) -> tuple[list[str], int]:
    """The same words wrapped eleven to a line, every line different from before, with a word
    added to about one line in fifty. Returns the lines and the words added."""
    rng = random.Random(seed)
    words = " ".join(lines).split()
    out = [" ".join(words[i : i + 11]) for i in range(0, len(words), 11)]
    added = 0
    for k, line in enumerate(out):
        if rng.random() < 0.02:
            out[k] = line + " amended"
            added += 1
    return out, added


def _rebuilds(old: str, new: str, segments: list[text_diff.Segment]) -> bool:
    return "".join(s.old for s in segments) == old and "".join(s.new for s in segments) == new


def test_a_reprinted_1167_page_bill_diffs_in_seconds() -> None:
    """Every line of a reprint differs, so one changed stretch covers the whole bill. `difflib`
    on its tokens took 16 seconds at 20 pages and hours at 1,167; anchors take seconds, and still
    find each added word."""
    old_lines = _bill(1167)
    new_lines, added = _reprint(old_lines)
    old, new = "\n".join(old_lines), "\n".join(new_lines)
    budget = text_diff.Budget()
    started = time.monotonic()
    segments = text_diff.diff(old, new, budget)
    assert time.monotonic() - started < 60
    assert _rebuilds(old, new, segments)
    assert text_diff.word_counts(segments) == (added, 0)
    assert budget.coarse == 0


def test_thousands_of_blank_lines_do_not_slow_the_paragraph_match() -> None:
    """A blank line equals every other blank line, so `difflib` on paragraphs is quadratic in
    them; past the limit, paragraphs are matched by anchors too."""
    old_lines = [x for line in _bill(600) for x in (line, "")]
    new_lines = list(old_lines)
    for k in range(0, len(new_lines), 400):
        new_lines[k] += " amended"
    old, new = "\n".join(old_lines), "\n".join(new_lines)
    started = time.monotonic()
    segments = text_diff.diff(old, new)
    assert time.monotonic() - started < 60
    assert _rebuilds(old, new, segments)
    assert text_diff.word_counts(segments) == (len(range(0, len(new_lines), 400)), 0)


def test_a_spent_budget_leaves_a_counted_coarse_change() -> None:
    """Past its work budget a diff stops matching: what is left stays one change, counted, and
    the segments still rebuild both texts exactly."""
    old_lines = _bill(200)
    new_lines, _ = _reprint(old_lines)
    old, new = "\n".join(old_lines), "\n".join(new_lines)
    budget = text_diff.Budget(cells=1000)
    segments = text_diff.diff(old, new, budget)
    assert budget.coarse > 0
    assert _rebuilds(old, new, segments)


def test_a_small_change_diffs_as_before() -> None:
    """Below the table's size the diff is unchanged: the bounded path is only for long ones."""
    segments = text_diff.diff("Pay 10 employees until 2030.", "Pay 12 employees until 2031.")
    assert [(s.op, s.old or s.new) for s in segments if s.op != "="] == [
        ("-", "10"),
        ("+", "12"),
        ("-", "2030"),
        ("+", "2031"),
    ]


# --- the publish writes only under its lock ----------------------------------------------------


def _watch(monitor: Any, pid: int) -> tuple[str, int]:
    """(state of the worker's connection, locks it holds on relations and advisory keys)."""
    [(state,)] = _rows(monitor, "select state from pg_stat_activity where pid = %s", (pid,))
    [(locks,)] = _rows(
        monitor,
        "select count(*) from pg_locks where pid = %s and locktype in ('relation', 'advisory')"
        " and relation is distinct from 'pg_locks'::regclass",
        (pid,),
    )
    return str(state), int(locks)


def test_no_lock_or_transaction_is_held_while_a_diff_is_computed(
    conn: Any, store: LocalRawStore, scratch_db: str, monkeypatch: Any
) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    [(pid,)] = _rows(conn, "select pg_backend_pid()")
    monitor = connect(scratch_db)
    seen: list[tuple[str, int]] = []
    real = fetch.diff_record

    def watched(*args: Any, **kwargs: Any) -> Any:
        seen.append(_watch(monitor, pid))
        return real(*args, **kwargs)

    monkeypatch.setattr(fetch, "diff_record", watched)
    run_id = start_run(conn, "bill-text", WA, "live")
    fetcher = FixtureFetcher()
    try:
        for v in THREE:
            done = fetch.fetch_text(conn, store, fetcher, run_id, versions[v])
            assert done.fetched and done.coarse == 0
    finally:
        monitor.close()
    # The second version diffs against the first, the third against the second.
    assert len(seen) == 2
    assert seen == [("idle", 0)] * 2

    # The publish still writes the same diffs the texts give.
    texts = {
        v: store.get(key).decode()
        for v, key in (
            (
                v,
                _rows(
                    conn,
                    "select text_object_key from core.bill_versions where id = %s",
                    (versions[v],),
                )[0][0],
            )
            for v in THREE
        )
    }
    for a, b in zip(THREE, THREE[1:], strict=False):
        cur = conn.cursor()
        expected = real(
            texts[a],
            texts[b],
            fetch._stored_lines(cur, versions[a]),
            fetch._stored_lines(cur, versions[b]),
        )
        conn.commit()
        [(added, removed, hunks, diff_version)] = _rows(
            conn,
            "select words_added, words_removed, hunks, diff_version from core.bill_version_diffs"
            " where from_version_id = %s and to_version_id = %s",
            (versions[a], versions[b]),
        )
        assert (added, removed, hunks) == expected
        assert diff_version == text_diff.DIFF_VERSION


def test_a_neighbour_that_changes_during_the_diff_is_diffed_again(
    conn: Any, store: LocalRawStore, scratch_db: str, monkeypatch: Any
) -> None:
    """The lock is taken after the diffs are computed, so a neighbour may get or lose its text
    meanwhile. The publish checks the neighbours under the lock and computes the diffs again."""
    _load_bill(conn, store)
    versions = _versions(conn)
    first, middle, last = (versions[v] for v in THREE)
    run_id = start_run(conn, "bill-text", WA, "live")
    fetcher = FixtureFetcher()
    for v in (first, last):
        fetch.fetch_text(conn, store, fetcher, run_id, v)

    other = connect(scratch_db)
    calls: list[tuple[str, str]] = []
    real = fetch.diff_record

    def removing(old: str, new: str, *args: Any, **kwargs: Any) -> Any:
        calls.append((old[:20], new[:20]))
        if len(calls) == 1:
            # The last version is withdrawn while the middle one's diffs are computed.
            cur = other.cursor()
            cur.execute("update core.bill_versions set removed_at = now() where id = %s", (last,))
            other.commit()
        return real(old, new, *args, **kwargs)

    monkeypatch.setattr(fetch, "diff_record", removing)
    try:
        done = fetch.fetch_text(conn, store, fetcher, run_id, middle)
    finally:
        other.close()
    # Two diffs planned (first to middle, middle to last), then one again (first to middle).
    assert len(calls) == 3
    assert done.fetched and done.diffs == 1
    pairs = set(
        _rows(
            conn, "select from_version_id::text, to_version_id::text from core.bill_version_diffs"
        )
    )
    assert (first, middle) in pairs
    assert (middle, last) not in pairs


def test_a_version_published_between_two_drops_their_diff_unless_asked_for(
    conn: Any, store: LocalRawStore
) -> None:
    """Diffs are computed before the lock, so versions can publish out of order: the last before
    the middle. Their diff was a neighbour pair until the middle arrived. It goes, unless a reader
    asked for it."""
    _load_bill(conn, store)
    versions = _versions(conn)
    first, middle, last = (versions[v] for v in THREE)
    run_id = start_run(conn, "bill-text", WA, "live")
    fetcher = FixtureFetcher()
    for v in (first, last):
        fetch.fetch_text(conn, store, fetcher, run_id, v)

    def pairs() -> set[tuple[str, str]]:
        return set(
            _rows(
                conn,
                "select from_version_id::text, to_version_id::text from core.bill_version_diffs",
            )
        )

    assert pairs() == {(first, last)}
    fetch.fetch_text(conn, store, fetcher, run_id, middle)
    assert pairs() == {(first, middle), (middle, last)}


def test_a_pair_a_reader_asked_for_is_kept(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    first, middle, last = (versions[v] for v in THREE)
    run_id = start_run(conn, "bill-text", WA, "live")
    fetcher = FixtureFetcher()
    for v in (first, last):
        fetch.fetch_text(conn, store, fetcher, run_id, v)
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, status)"
        " values ('diff_versions', %s::jsonb, %s, 'done')",
        (f'{{"from": "{first}", "to": "{last}"}}', f"diff_versions:{first}:{last}"),
    )
    conn.commit()
    fetch.fetch_text(conn, store, fetcher, run_id, middle)
    pairs = set(
        _rows(
            conn, "select from_version_id::text, to_version_id::text from core.bill_version_diffs"
        )
    )
    assert pairs == {(first, middle), (middle, last), (first, last)}


# --- K-201: every kind of work is charged, and each diff has its own budget -------------------


def test_repeated_boilerplate_is_charged_for_every_match_search() -> None:
    """A thousand sections, each a unique heading, one identical boilerplate paragraph, and an
    edited payment line. One `difflib` search is cheap, but it searches again after each match;
    every search is charged, so the diff stays bounded."""
    old = "\n".join(
        f"Sec. {k}. Heading {k}.\nThe department shall adopt rules to implement this section."
        f"\nThe payment is {k} dollars."
        for k in range(1000)
    )
    new = old.replace(" dollars.", " dollars a year.")
    budget = text_diff.Budget()
    started = time.monotonic()
    segments = text_diff.diff(old, new, budget)
    assert time.monotonic() - started < 30
    assert _rebuilds(old, new, segments)
    assert text_diff.word_counts(segments) == (2000, 0)
    assert budget.cells < text_diff.WORK_BUDGET_CELLS


def test_small_tables_are_charged_and_stop_at_the_budget() -> None:
    """Each changed paragraph's own small table is charged too: a bill of many short edits
    cannot fill more cells than its budget."""
    old_lines = _bill(50)
    new_lines = [re.sub(r"\bw17\b", "x17", line) for line in old_lines]
    old, new = "\n".join(old_lines), "\n".join(new_lines)
    full = text_diff.Budget()
    text_diff.diff(old, new, full)
    spent = text_diff.WORK_BUDGET_CELLS - full.cells
    assert spent > 0 and full.coarse == 0
    small = text_diff.Budget(cells=spent // 2)
    segments = text_diff.diff(old, new, small)
    assert small.coarse > 0 and small.cells >= 0
    assert _rebuilds(old, new, segments)


def test_each_neighbour_diff_gets_its_own_budget(
    conn: Any, store: LocalRawStore, monkeypatch: Any
) -> None:
    """The middle version's two diffs each start with a full budget, so an expensive first diff
    never coarsens the second."""
    _load_bill(conn, store)
    versions = _versions(conn)
    first, middle, last = (versions[v] for v in THREE)
    run_id = start_run(conn, "bill-text", WA, "live")
    fetcher = FixtureFetcher()
    for v in (first, last):
        fetch.fetch_text(conn, store, fetcher, run_id, v)
    budgets: list[tuple[int, int]] = []
    real = fetch.diff_record

    def spy(*args: Any) -> Any:
        budget = args[4]
        budgets.append((id(budget), budget.cells))
        budget.cells = 0  # this diff spends everything
        return real(*args)

    monkeypatch.setattr(fetch, "diff_record", spy)
    fetch.fetch_text(conn, store, fetcher, run_id, middle)
    assert len(budgets) == 2
    assert budgets[0][0] != budgets[1][0]
    assert [cells for _, cells in budgets] == [text_diff.WORK_BUDGET_CELLS] * 2


def test_a_neighbour_reprinted_on_other_pages_is_diffed_again(
    conn: Any, store: LocalRawStore, scratch_db: str, monkeypatch: Any
) -> None:
    """A new PDF of the same words keeps the text key but can move the words to other pages.
    The hunks' pages come from the line map, so a changed line map means diffing again."""
    _load_bill(conn, store)
    versions = _versions(conn)
    first, middle = versions[THREE[0]], versions[THREE[1]]
    run_id = start_run(conn, "bill-text", WA, "live")
    fetcher = FixtureFetcher()
    fetch.fetch_text(conn, store, fetcher, run_id, first)

    other = connect(scratch_db)
    calls = 0
    real = fetch.diff_record

    def repaginating(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            cur = other.cursor()
            cur.execute(
                "update core.bill_version_line_maps set pages = array(select p + 1"
                " from unnest(pages) p) where version_id = %s",
                (first,),
            )
            other.commit()
        return real(*args)

    monkeypatch.setattr(fetch, "diff_record", repaginating)
    try:
        fetch.fetch_text(conn, store, fetcher, run_id, middle)
    finally:
        other.close()
    assert calls == 2
    cur = conn.cursor()
    first_lines = fetch._stored_lines(cur, first)
    conn.commit()
    [(hunks,)] = _rows(
        conn,
        "select hunks from core.bill_version_diffs where from_version_id = %s"
        " and to_version_id = %s",
        (first, middle),
    )
    ends = [ln[3] for ln in first_lines]
    assert all(
        h["old_at"] == fetch._locate(first_lines, h["change_old_offset"], ends) for h in hunks
    )
