"""The deploy's worker job passes only when the archbox is standing in (K-1234, decision 1002)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[3]


def run_step(tmp_path: Path, ssh: int, standin: bool) -> tuple[int, str, int]:
    """The step's exit code, its outputs, and how often it tried to connect."""
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())
    step, keys, _ = workflow["jobs"]["worker"]["steps"]
    assert step["id"] == "ssh" and keys["if"] == "steps.ssh.outputs.standin != 'true'"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {
        "ssh": f'echo try >> "{tmp_path}/tries"; exit {ssh}',
        "systemctl": '[ "$*" = "--user is-active --quiet kestrel-standin" ] || exit 9; '
        f"exit {0 if standin else 3}",
        "sleep": "exit 0",
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text(f"#!/bin/bash\n{body}\n")
        (bin_dir / name).chmod(0o755)
    out = subprocess.run(
        ["bash", "-e", "-c", str(step["run"])],
        env=os.environ
        | {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "SHA": "abc123",
            "HOST": "worker.test",
            "USER_NAME": "kestrel",
            "KEY": "k",
            "KNOWN_HOSTS": "h",
            "RUNNER_TEMP": str(tmp_path),
            "GITHUB_OUTPUT": str(tmp_path / "output"),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = tmp_path / "output"
    tries = (tmp_path / "tries").read_text().count("try")
    return out.returncode, output.read_text() if output.exists() else "", tries


@pytest.mark.parametrize(
    ("ssh", "standin", "code", "output", "tries"),
    [
        (0, False, 0, "", 1),  # a normal deploy
        (255, True, 0, "standin=true\n", 1),  # down, and the archbox does its jobs
        (255, False, 255, "", 2),  # down, and nothing does its jobs: fail after one retry
        (1, True, 1, "", 1),  # it answered and the deploy failed: always a failure
        (1, False, 1, "", 1),
    ],
)
def test_worker_step(
    tmp_path: Path, ssh: int, standin: bool, code: int, output: str, tries: int
) -> None:
    assert run_step(tmp_path, ssh, standin) == (code, output, tries)
