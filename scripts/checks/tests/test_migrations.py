"""The Alembic revisions in a tree form one chain with unique ids (decision 0153)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks.migrations import MAX_ID, Revision, parse, problems

V = "packages/schema/alembic/versions/"


def rev(name: str, revision: str, *down: str) -> Revision:
    return Revision(V + name + ".py", revision, down)


def sql(*revs: Revision) -> set[str]:
    return {r.path[:-3] + ".sql" for r in revs}


def check(*revs: Revision) -> list[str]:
    return problems(list(revs), sql(*revs))


BASE = rev("0001_baseline", "0001")
NUMBERED = rev("0002_next", "0002", "0001")


def test_one_chain_passes() -> None:
    assert check(BASE, NUMBERED) == []


def test_new_style_ids_chain_after_numbered_ones() -> None:
    new = rev("k158_task_status", "k158_task_status", "0002")
    assert check(BASE, NUMBERED, new) == []


def test_a_numbered_migration_from_an_open_pull_request_still_passes_when_it_chains() -> None:
    # PR 203's 0029_early_actions, once it follows the head of main.
    assert check(BASE, NUMBERED, rev("0029_early_actions", "0029", "0002")) == []


def test_two_migrations_after_the_same_revision_make_two_heads() -> None:
    a = rev("k158_a", "k158_a", "0002")
    b = rev("k159_b", "k159_b", "0002")
    [msg] = check(BASE, NUMBERED, a, b)
    assert "exactly one head, found 2" in msg and "k158_a" in msg and "k159_b" in msg


def test_a_migration_that_skips_the_head_fails() -> None:
    # The PR 203 case: 0029 follows 0001 while main's head is 0002.
    [msg] = check(BASE, NUMBERED, rev("0029_early_actions", "0029", "0001"))
    assert "exactly one head" in msg


def test_a_repeated_id_fails() -> None:
    errors = check(BASE, NUMBERED, rev("0002_other", "0002", "0001"))
    assert any("both use revision id '0002'" in e for e in errors)


def test_a_missing_down_revision_fails() -> None:
    errors = check(BASE, rev("k158_x", "k158_x", "k157_not_merged"))
    assert any("follows 'k157_not_merged'" in e for e in errors)


def test_two_bases_fail() -> None:
    errors = check(BASE, rev("k158_root", "k158_root"))
    assert any("exactly one base, found 2" in e for e in errors)


def test_an_id_longer_than_alembic_version_holds_fails() -> None:
    long = "k158_" + "x" * MAX_ID
    errors = check(BASE, rev(long, long, "0001"))
    assert any("at most 32" in e for e in errors)


def test_a_stub_without_its_sql_file_fails() -> None:
    errors = problems([BASE, NUMBERED], sql(BASE))
    assert any("0002_next.py has no .sql file" in e for e in errors)


def test_a_merge_revision_joins_two_heads() -> None:
    a = rev("k158_a", "k158_a", "0002")
    b = rev("k159_b", "k159_b", "0002")
    m = rev("k160_merge", "k160_merge", "k158_a", "k159_b")
    assert check(BASE, NUMBERED, a, b, m) == []


def test_a_revision_that_follows_itself_fails() -> None:
    errors = check(BASE, NUMBERED, rev("k159_new", "k159_new", "k159_new"))
    assert any("cycle through ['k159_new']" in e for e in errors)


def test_a_loop_of_two_revisions_fails() -> None:
    a = rev("k158_a", "k158_a", "k159_b")
    b = rev("k159_b", "k159_b", "k158_a")
    errors = check(BASE, NUMBERED, a, b)
    assert any("cycle through ['k158_a', 'k159_b']" in e for e in errors)


def test_parse_reads_the_stub_forms_in_the_repo() -> None:
    body = 'revision = "0012"\ndown_revision = "0015"  # K58-RECHAIN\nbranch_labels = None\n'
    assert parse("x.py", body) == Revision("x.py", "0012", ("0015",))
    assert parse("y.py", 'revision: str = "0001"\ndown_revision = None\n').down == ()


def test_parse_rejects_a_stub_without_a_revision() -> None:
    with pytest.raises(ValueError):
        parse("x.py", 'down_revision = "0001"\n')


def test_the_repo_passes() -> None:
    versions = Path(V)
    revs = [parse(str(p), p.read_text(encoding="utf-8")) for p in sorted(versions.glob("*.py"))]
    assert problems(revs, {str(p) for p in versions.glob("*.sql")}) == []
