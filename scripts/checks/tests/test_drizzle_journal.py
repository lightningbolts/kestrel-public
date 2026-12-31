"""The Drizzle journal never orders a migration so the migrator skips it (K-744, decision 0711)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.checks.drizzle_journal import DRIZZLE, main, problems


def entry(idx: int, when: int, name: str = "x") -> dict[str, object]:
    tag = f"{idx:04d}_{name}"
    return {"idx": idx, "version": "7", "when": when, "tag": tag, "breakpoints": True}


def files(*entries: dict[str, object]) -> set[str]:
    return {f"{e['tag']}.sql" for e in entries}


def test_increasing_journal_passes() -> None:
    es = [entry(0, 10), entry(1, 20), entry(2, 21)]
    assert problems(es, files(*es)) == []


def test_a_when_before_the_last_fails() -> None:
    # The 0030 case: the entry before it had a later "when", so the migrator skipped it.
    es = [entry(0, 10), entry(1, 1797000000000), entry(2, 1796890184931)]
    found = problems(es, files(*es))
    assert len(found) == 1
    assert "0002_x" in found[0] and "1797000000001" in found[0]


def test_an_equal_when_fails() -> None:
    es = [entry(0, 10), entry(1, 10)]
    assert problems(es, files(*es)) != []


def test_a_gap_a_wrong_tag_or_a_missing_sql_fails() -> None:
    es = [entry(0, 10), entry(2, 20)]
    assert any("expected 1" in p for p in problems(es, files(*es)))
    bad = [{"idx": 0, "version": "7", "when": 1, "tag": "0001_x", "breakpoints": True}]
    assert any("must start with 0000_" in p for p in problems(bad, {"0001_x.sql"}))
    es = [entry(0, 10)]
    assert any("no 0000_x.sql" in p for p in problems(es, set()))


def test_the_repo_journal_passes() -> None:
    assert main(["drizzle_journal.py", str(DRIZZLE)]) == 0


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "packages/schema/drizzle").exists(),
    reason="open-core mode: requires Drizzle migrations",
)
def test_the_repo_exception_needs_0031_after_0029() -> None:
    path = Path(DRIZZLE) / "meta" / "_journal.json"
    entries = json.loads(path.read_text())["entries"]
    when = {e["tag"]: e["when"] for e in entries}
    assert when["0031_ai_output_facts_apply"] > when["0029_ai_subjects"]
    without_fix = [e for e in entries if e["tag"] != "0031_ai_output_facts_apply"]
    sql = {f"{e['tag']}.sql" for e in entries}
    assert any("0031_ai_output_facts_apply" in p for p in problems(without_fix, sql))
