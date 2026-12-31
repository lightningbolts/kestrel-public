"""Main's ci skips its tests only for code a pull request's ci passed on (decision 0922)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks import tested_tree

ROOT = Path(__file__).parents[3]
TREE = "a" * 40
REPO = "owner/kestrel"
RUN: dict[str, Any] = {
    "path": ".github/workflows/ci.yml",
    "event": "pull_request",
    "status": "completed",
    "conclusion": "success",
    "head_repository": {"full_name": REPO},
    "html_url": "https://example.test/run/7",
}


def github(run: dict[str, Any] | None = None, **artifact: Any) -> Any:
    found = {"name": f"tested-tree-{TREE}", "expired": False, "workflow_run": {"id": 7}} | artifact

    def get(path: str) -> Any:
        if "/actions/artifacts?" in path:
            assert f"name=tested-tree-{TREE}&" in path
            return {"artifacts": [found]}
        assert path == f"repos/{REPO}/actions/runs/7"
        return RUN | (run or {})

    return get


def test_a_passed_pull_request_check_of_the_same_tree_counts() -> None:
    assert tested_tree.passed_run(TREE, REPO, github()) == RUN["html_url"]


@pytest.mark.parametrize(
    "run",
    [
        {"conclusion": "failure"},
        {"conclusion": None, "status": "in_progress"},
        {"event": "push"},
        {"path": ".github/workflows/worker-job.yml"},
        {"head_repository": {"full_name": "someone/fork"}},
        {"head_repository": None},
    ],
)
def test_any_other_run_does_not(run: dict[str, Any]) -> None:
    assert tested_tree.passed_run(TREE, REPO, github(run)) is None


@pytest.mark.parametrize("artifact", [{"expired": True}, {"name": "tested-tree-" + "b" * 40}])
def test_an_expired_or_other_record_does_not(artifact: dict[str, Any]) -> None:
    assert tested_tree.passed_run(TREE, REPO, github(**artifact)) is None


def test_a_failed_lookup_runs_everything(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)

    def refused(path: str) -> Any:
        raise subprocess.CalledProcessError(1, "gh")

    for get in (refused, lambda path: {}, lambda path: {"artifacts": None}):
        assert tested_tree.main([TREE], get) == 0
        assert capsys.readouterr().out == "same=false\n"
    assert tested_tree.main([TREE], github()) == 0
    assert capsys.readouterr().out == "same=true\n"


def test_the_workflow_looks_only_on_a_first_run_on_main_and_records_last() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    jobs = workflow["jobs"]
    first_on_main = "${{ github.event_name == 'push' && github.run_attempt == 1 }}"
    pull = "github.event_name == 'pull_request'"
    if "prep" in jobs:
        prep_steps = jobs["prep"]["steps"]
        at = next(i for i, s in enumerate(prep_steps) if s.get("id") == "tested")
        assert prep_steps[at]["env"]["LOOK"] == first_on_main
        for name in ("python", "web"):
            assert jobs[name]["if"] == "needs.prep.outputs.same != 'true'"
        ci_steps = jobs["ci"]["steps"]
        assert [s["if"] for s in ci_steps[-2:]] == [pull] * 2
        assert ci_steps[-1]["with"]["name"] == "tested-tree-${{ needs.prep.outputs.tree }}"
        return
    steps = jobs["ci"]["steps"]
    at = next(i for i, s in enumerate(steps) if s.get("id") == "tested")
    assert steps[at]["env"]["LOOK"] == first_on_main
    # The record is stored after every check, and only when none failed: no `always()`.
    assert [s["if"] for s in steps[-2:]] == [pull] * 2
    assert steps[-1]["with"]["name"] == "tested-tree-${{ steps.tested.outputs.tree }}"
    # Every other step runs unless the same code passed, and none is cut from a pull request.
    for step in steps[at + 1 : -2]:
        gate = step["if"]
        assert "steps.tested.outputs.same != 'true'" in gate or gate == pull, step


def test_make_test_still_runs_every_part() -> None:
    plan = subprocess.run(
        ["make", "-n", "test"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout
    for part in (
        "schema-test.sh",
        "schema-drift.sh",
        "positions-migration-test.sh",
        "checks/rls.py",
        "drizzle_snapshot.py",
        "restore-test.sh",
        "pytest -n",
        "-r test",
    ):
        assert part in plan, part
