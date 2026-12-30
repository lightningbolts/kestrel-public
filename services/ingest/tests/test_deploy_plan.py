"""The deploy plan step deploys a commit on main that is newer than production (decision 0117)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[3]

# Stands in for `gh api`. Main's history is HISTORY (oldest first); a commit not in it is on
# another branch. LAST is the last commit the plan recorded, empty for none; a POST appends the
# new record to RECORDED. GREEN lists the commits whose ci passed on a push to main, newest run
# first (decision 0503).
GH_STUB = f"""#!{sys.executable}
import json, os, sys
args = sys.argv[2:]
if "-X" in args:
    assert args[args.index("-X") + 1] == "POST" and args[2].endswith("/deployments"), args
    with open(os.environ["RECORDED"], "a") as f:
        f.write(json.dumps(json.load(sys.stdin)) + "\\n")
    sys.exit(0)
path = args[0]
history = os.environ["HISTORY"].split()
if path.endswith("/commits/main"):
    print(history[-1])
elif "/compare/" in path:
    base, head = path.split("/compare/")[1].split("...")
    if base not in history or head not in history:
        print("diverged")
    else:
        b, h = history.index(base), history.index(head)
        print("identical" if b == h else "ahead" if h > b else "behind")
elif "/deployments?environment=kestrel-release&" in path:
    print(os.environ["LAST"])
elif "/actions/workflows/ci.yml/runs?branch=main&event=push&status=success&" in path:
    if os.environ.get("GREEN") == "403":
        sys.exit("gh: Resource not accessible by integration (HTTP 403)")
    for c in os.environ.get("GREEN", "").split():
        print(c)
else:
    sys.exit("unexpected gh call: " + path)
"""


def run_plan(
    tmp_path: Path,
    sha: str,
    history: str,
    last: str,
    conclusion: str = "success",
    green: str = "",
    ok: bool = True,
    hosts: str = "true",
) -> tuple[dict[str, str], list[dict[str, object]]]:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())
    (step,) = workflow["jobs"]["plan"]["steps"]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    output = tmp_path / "output"
    out = subprocess.run(
        ["bash", "-e", "-c", str(step["run"])],
        cwd=tmp_path,
        env=os.environ
        | {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "SHA": sha,
            "CONCLUSION": conclusion,
            "GREEN": green,
            "REPO": "owner/kestrel",
            "GH_TOKEN": "x",
            "HAS_DB": hosts,
            "HAS_CF": hosts,
            "HAS_WORKER": hosts,
            "HISTORY": history,
            "LAST": last,
            "RECORDED": str(tmp_path / "recorded.jsonl"),
            "GITHUB_OUTPUT": str(output),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    if not ok:
        assert out.returncode != 0, out.stdout + out.stderr
        return {}, []
    assert out.returncode == 0, out.stdout + out.stderr
    recorded = tmp_path / "recorded.jsonl"
    records = (
        [json.loads(line) for line in recorded.read_text().splitlines()]
        if recorded.exists()
        else []
    )
    return dict(line.split("=", 1) for line in output.read_text().splitlines()), records


@pytest.mark.parametrize(
    ("sha", "last", "deploys"),
    [
        ("d", "c", True),  # the tip, ahead of production
        ("d", "", True),  # nothing deployed yet
        ("d", "d", True),  # a rerun of the deployed tip
        ("c", "b", True),  # main moved on, but c is still newer than production: the starvation fix
        ("b", "c", False),  # an older commit's rerun would roll production back
        ("x", "c", False),  # not on main
    ],
)
def test_plan_deploys_only_forward_commits_on_main(
    tmp_path: Path, sha: str, last: str, deploys: bool
) -> None:
    plan, records = run_plan(tmp_path, sha, "a b c d", last)
    assert plan["sha"] == sha
    want = "true" if deploys else "false"
    assert (plan["migrate"], plan["web"], plan["worker"]) == (want, want, want)
    # A deploy records its commit in kestrel-release before any job runs; a skip records nothing.
    if deploys:
        assert [(r["ref"], r["environment"], r["required_contexts"]) for r in records] == [
            (sha, "kestrel-release", [])
        ]
    else:
        assert records == []


@pytest.mark.parametrize(
    ("green", "last", "deploys"),
    [
        # 2026-12-03: c's pending deploy was displaced by d's run, and d failed ci. Deploy c.
        ("c b a", "b", "c"),
        ("b c a", "a", "c"),  # runs are not in commit order (a rerun): still the newest commit
        ("x c", "b", "c"),  # a green commit not on main is passed over
        ("c b", "c", None),  # production already has the newest green commit: nothing to redeploy
        ("", "c", None),  # no green commit at all
        ("b", "c", None),  # the newest green commit is older than production: never roll back
    ],
)
def test_failed_ci_run_deploys_the_newest_green_commit(
    tmp_path: Path, green: str, last: str, deploys: str | None
) -> None:
    plan, records = run_plan(tmp_path, "d", "a b c d", last, conclusion="failure", green=green)
    want = "true" if deploys else "false"
    assert (plan["migrate"], plan["web"], plan["worker"]) == (want, want, want)
    if deploys:
        assert plan["sha"] == deploys
        assert [(r["ref"], r["environment"]) for r in records] == [(deploys, "kestrel-release")]
    else:
        assert records == []


def test_plan_runs_for_any_push_to_main_but_never_a_pull_request() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())
    cond = " ".join(workflow["jobs"]["plan"]["if"].split())
    assert "github.event.workflow_run.event == 'push'" in cond
    assert "conclusion" not in cond


def test_runs_that_never_deploy_stay_out_of_the_deploy_queue() -> None:
    """A pull request's ci run must not take the one pending slot and cancel a main deploy."""
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())
    group = " ".join(workflow["concurrency"]["group"].split())
    gate = " ".join(workflow["jobs"]["plan"]["if"].split())
    assert workflow["concurrency"]["cancel-in-progress"] is False
    # The shared queue is entered on exactly the plan job's condition; every other run is alone.
    assert group == (
        "${{ (" + gate + ") && 'deploy-production' || format('deploy-skip-{0}', github.run_id) }}"
    )


def test_a_failed_green_run_listing_fails_the_plan(tmp_path: Path) -> None:
    """A 403 from the runs listing must fail loudly, never read as 'no green commit'."""
    run_plan(tmp_path, "d", "a b c d", "b", conclusion="failure", green="403", ok=False)
    assert not (tmp_path / "recorded.jsonl").exists()


def test_the_workflow_token_can_read_ci_runs() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())
    assert workflow["permissions"].get("actions") in ("read", "write")


@pytest.mark.parametrize(
    ("conclusion", "green", "last", "blocked"),
    [
        ("failure", "c b a", "b", False),  # the newest green commit deploys in its place
        ("failure", "c b", "c", True),  # nothing to deploy, and d never reached production
        ("timed_out", "", "c", True),
        ("failure", "", "", True),  # nothing was ever deployed
        ("failure", "e", "e", False),  # a later commit holding d is already in production
        ("cancelled", "c", "c", False),  # a superseded run, not a failure
        ("success", "", "e", False),  # an older green commit: nothing to deploy
    ],
)
def test_a_failed_commit_that_stays_undeployed_is_reported(
    tmp_path: Path, conclusion: str, green: str, last: str, blocked: bool
) -> None:
    plan, _ = run_plan(tmp_path, "d", "a b c d e", last, conclusion=conclusion, green=green)
    assert plan["blocked"] == ("true" if blocked else "false")


def test_a_repository_with_no_hosts_reports_nothing(tmp_path: Path) -> None:
    plan, _ = run_plan(tmp_path, "d", "a b c d", "", conclusion="failure", hosts="false")
    assert plan["blocked"] == "false"


def test_a_blocked_deploy_fails_the_run() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())
    assert workflow["jobs"]["plan"]["outputs"]["blocked"] == "${{ steps.plan.outputs.blocked }}"
    job = workflow["jobs"]["not-deployed"]
    assert job["needs"] == "plan"
    assert job["if"] == "needs.plan.outputs.blocked == 'true'"
    (step,) = job["steps"]
    out = subprocess.run(
        ["bash", "-e", "-c", str(step["run"])],
        env=os.environ | {"SHA": "d"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode == 1
    assert "::error" in out.stdout
