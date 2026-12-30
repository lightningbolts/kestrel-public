"""Task files in docs/tasks/ are well formed and never repeat a task (decision 0153)."""

from __future__ import annotations

from pathlib import Path

from scripts.checks.tasks import LEGACY, TASKS, load

LEGACY_TEXT = """# Kestrel tasks

## Phase 1

### [x] K-01 Repo foundation
- **Done when:** it builds.

### [ ] K-05b Washington live runner
- **Done when:** it runs.
"""


def body(heading: str) -> str:
    return f"{heading}\n- **Build:** a thing.\n- **Done when:** it works.\n"


def test_tasks_list_legacy_first_then_files_by_number() -> None:
    files = {
        "K-200.md": body("# [ ] K-200 Later"),
        "K-158.md": body("# [x] K-158 Earlier"),
    }
    tasks, errors = load(LEGACY_TEXT, files)
    assert errors == []
    assert [t.id for t in tasks] == ["K-01", "K-05b", "K-158", "K-200"]
    assert [t.done for t in tasks] == [True, False, True, False]


def test_a_task_in_both_places_fails() -> None:
    _, errors = load(LEGACY_TEXT, {"K-01.md": body("# [ ] K-01 Again")})
    assert errors == ["docs/tasks/K-01.md: K-01 is already in docs/TASKS.md as K-01"]


def test_a_zero_padded_number_is_the_same_task() -> None:
    _, errors = load(LEGACY_TEXT, {"K-001.md": body("# [ ] K-001 Again")})
    assert errors == ["docs/tasks/K-001.md: K-001 is already in docs/TASKS.md as K-01"]
    _, errors = load("", {"K-7.md": body("# [ ] K-7 A"), "K-07.md": body("# [ ] K-07 B")})
    assert len(errors) == 1


def test_a_wrong_extension_fails() -> None:
    _, errors = load("", {"K-159.MD": body("# [ ] K-159 Write fixtures")})
    assert any("name it K-<number>.md" in e for e in errors)


def test_a_heading_that_does_not_match_the_file_name_fails() -> None:
    _, errors = load("", {"K-158.md": body("# [ ] K-159 Wrong number")})
    assert any("the heading says K-159" in e for e in errors)


def test_a_misnamed_file_fails() -> None:
    _, errors = load("", {"k158-status.md": body("# [ ] K-158 Title")})
    assert any("name it K-<number>.md" in e for e in errors)


def test_a_file_without_a_status_heading_fails() -> None:
    _, errors = load("", {"K-158.md": body("# K-158 No box")})
    assert any("first line must be" in e for e in errors)


def test_a_file_without_done_when_fails() -> None:
    _, errors = load("", {"K-158.md": "# [ ] K-158 Title\n- **Build:** a thing.\n"})
    assert any("Done when" in e for e in errors)


def test_the_repo_passes_and_keeps_every_legacy_task() -> None:
    files = {p.name: p.read_text() for p in TASKS.iterdir() if p.name != "README.md"}
    text = Path(LEGACY).read_text()
    tasks, errors = load(text, files)
    assert errors == []
    assert len(tasks) == text.count("\n### [") + len(files)
