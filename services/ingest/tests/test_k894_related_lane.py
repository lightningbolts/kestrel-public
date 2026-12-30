"""K-894: the related-bills rebuild runner takes a live-lane slot (decision 0797).

Under `kestrel_ingest.text.worker` it shared the catch-up lane's two slots with the main text
worker and the dashboards job, waited 50 minutes and skipped every start.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import kestrel_ingest.text.related_runner as related_runner
import pytest

ROOT = Path(__file__).resolve().parents[3]


def _slot_re(name: str) -> re.Pattern[str]:
    slot = (ROOT / "infra" / "worker" / "slot.sh").read_text()
    m = re.search(name + r'="\$\{KC_[A-Z_]+_RE:-(\^.*?)\}"', slot)
    assert m is not None, f"slot.sh has no default {name}"
    return re.compile(m.group(1))


def test_related_runner_is_in_the_live_lane() -> None:
    catchup = _slot_re("catchup_re")
    free = _slot_re("free_re")
    assert not catchup.match("kestrel_ingest.text.related_runner")
    # Not a slot-free poller either: it does hold a connection while it runs.
    assert not free.match("kestrel_ingest.text.related_runner")
    # The main text worker stays in the catch-up lane.
    assert catchup.match("kestrel_ingest.text.worker")


def test_related_runner_runs_the_worker_related_only(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_main(argv: list[str] | None = None) -> int:
        seen.append(list(argv or []))
        return 0

    monkeypatch.setattr(related_runner.worker, "main", fake_main)
    assert related_runner.main(["--limit", "3000"]) == 0
    assert seen == [["--related-only", "--limit", "3000"]]


def test_related_runner_reads_sys_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(related_runner.worker, "main", lambda argv=None: seen.append(argv) or 0)
    monkeypatch.setattr(related_runner.sys, "argv", ["related_runner", "--limit", "5"])
    assert related_runner.main() == 0
    assert seen == [["--related-only", "--limit", "5"]]
