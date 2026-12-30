"""Two open pull requests must not claim one migration slot or decision number (0134, 0156)."""

from __future__ import annotations

import subprocess

import pytest

from scripts.checks import migration_collisions as check
from scripts.checks.migration_collisions import collisions, migrations

A = "packages/schema/alembic/versions/"


def alembic(rev: str, down: str, body: str = "") -> str:
    return f'revision = "{rev}"\ndown_revision = "{down}"\n{body}'


def test_two_migrations_after_the_same_revision_collide() -> None:
    older = migrations(145, {A + "0023_person_merges.py": alembic("0023", "0022")})
    newer = migrations(162, {A + "0023_fiscal_notes.py": alembic("0023", "0022", "# notes")})
    bad = collisions(newer, older)
    assert {a.slot for a, _ in bad} == {"alembic after 0022", "alembic revision 0023"}
    assert all(b.pr == 145 for _, b in bad)


def test_only_the_newer_pull_request_fails() -> None:
    older = migrations(145, {A + "0023_a.py": alembic("0023", "0022")})
    newer = migrations(162, {A + "0023_b.py": alembic("0023", "0022", "# b")})
    assert collisions(older, newer) == []


def test_a_chained_migration_does_not_collide() -> None:
    older = migrations(145, {A + "0023_person_merges.py": alembic("0023", "0022")})
    newer = migrations(159, {A + "0023_run_owner.py": alembic("0024", "0023")})
    assert collisions(newer, older) == []


def test_the_same_file_in_two_pull_requests_does_not_collide() -> None:
    same = {A + "0023_person_merges.py": alembic("0023", "0022")}
    assert collisions(migrations(170, same), migrations(145, same)) == []


def test_drizzle_migrations_with_one_number_collide() -> None:
    older = migrations(168, {"packages/schema/drizzle/0009_domain_joining.sql": "select 1;"})
    newer = migrations(175, {"packages/schema/drizzle/0009_other.sql": "select 2;"})
    assert [a.slot for a, _ in collisions(newer, older)] == ["drizzle 0009"]


def test_other_files_are_ignored() -> None:
    assert (
        migrations(1, {"packages/schema/drizzle/meta/_journal.json": "{}", "README.md": ""}) == []
    )


def test_two_decisions_with_one_number_collide() -> None:
    older = migrations(207, {"docs/decisions/0154-identifier-stats.md": "# 0154 a"})
    newer = migrations(208, {"docs/decisions/0154-view-history.md": "# 0154 b"})
    assert [a.slot for a, _ in collisions(newer, older)] == ["decision 0154"]


def test_one_decision_edited_in_a_stacked_pull_request_does_not_collide() -> None:
    older = migrations(206, {"docs/decisions/0155-house-floor.md": "# 0155 draft"})
    newer = migrations(209, {"docs/decisions/0155-house-floor.md": "# 0155 revised"})
    assert collisions(newer, older) == []


def test_two_decisions_with_one_number_collide_even_with_the_same_text() -> None:
    older = migrations(207, {"docs/decisions/0154-a.md": "# same"})
    newer = migrations(208, {"docs/decisions/0154-b.md": "# same"})
    assert [a.slot for a, _ in collisions(newer, older)] == ["decision 0154"]


def test_a_file_list_cut_at_the_cap_is_read_from_the_head(monkeypatch: pytest.MonkeyPatch) -> None:
    hidden = "packages/schema/drizzle/0041_topics.sql"
    calls: list[tuple[str, ...]] = []

    def fake_git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=f"{hidden}\n", stderr="")

    monkeypatch.setattr(check, "git", fake_git)
    short = ["README.md"] * (check.FILES_CAP - 1)
    assert check.paths_of(7, short) == short
    assert calls == []
    assert check.paths_of(7, ["README.md"] * check.FILES_CAP) == [hidden]
    assert calls[0][:4] == ("ls-tree", "-r", "--name-only", "refs/remotes/pr/7")
