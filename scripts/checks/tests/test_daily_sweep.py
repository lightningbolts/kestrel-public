"""The daily sweep runs both local cleanups, and one failing never skips the other
(scripts/dev/daily-sweep.sh, decision 0973)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
STEPS = ["scripts.dev.prune_worktrees", "scripts.testing.clean_test_dbs"]


@pytest.mark.parametrize("failing", ["none", *STEPS])
def test_both_cleanups_run_whichever_fails(tmp_path: Path, failing: str) -> None:
    log = tmp_path / "log"
    uv = tmp_path / "uv"
    uv.write_text(
        f'#!/bin/sh\nfor last; do :; done\necho "$last" >>"{log}"\n[ "$last" != "{failing}" ]\n'
    )
    uv.chmod(0o755)
    done = subprocess.run(
        ["/bin/sh", str(ROOT / "scripts/dev/daily-sweep.sh"), str(uv)], check=False
    )
    assert log.read_text().split() == STEPS
    assert done.returncode == (0 if failing == "none" else 1)


def test_the_installer_schedules_the_daily_sweep() -> None:
    text = (ROOT / "scripts/dev/install-worktree-sweep.sh").read_text()
    assert "<string>$repo/scripts/dev/daily-sweep.sh</string>" in text
