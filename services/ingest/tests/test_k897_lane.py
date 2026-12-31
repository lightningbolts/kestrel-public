"""K-897 keeps paced fetches outside the catch-up lane."""

from pathlib import Path

import pytest
from test_k894_related_lane import ROOT, _slot_re


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_scheduled_text_lanes() -> None:
    lines = (ROOT / "infra/cron/crontab").read_text().splitlines()
    (worker,) = [
        line
        for line in lines
        if " -m kestrel_ingest.text.worker " in line and not line.startswith("#")
    ]
    (fleet,) = [
        line
        for line in lines
        if " -m kestrel_ingest.text.fleet " in line and not line.startswith("#")
    ]
    assert "flock -n /tmp/kestrel-text.lock" in worker and "slot.sh" in worker
    assert "text.worker --no-fetch --no-related --budget-minutes 15" in worker
    assert _slot_re("catchup_re").match("kestrel_ingest.text.worker")
    assert "slot.sh" not in fleet and "flock -n /tmp/kestrel-text-fleet.lock" in fleet
    assert "text.fleet --hours 1 --writers 2" in fleet
    assert _slot_re("free_re").match("kestrel_ingest.text.fleet")


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_state_text_loaders_take_turns_in_the_live_lane() -> None:
    # Each holds one paced site; three of them filled the two catch-up slots, so daily jobs
    # (orders, people, fiscal, Open States) skipped. They now share one lock, so one writes at a
    # time, 17 minutes each (decision 0800). The bulk listings stay in the catch-up lane.
    catchup, free = _slot_re("catchup_re"), _slot_re("free_re")
    lines = (ROOT / "infra/cron/crontab").read_text().splitlines()
    for module, minute in (
        ("kestrel_ingest.adapters.tx_tlo.text", "12"),
        ("kestrel_ingest.adapters.il_ilga.text", "32"),
        ("kestrel_ingest.adapters.ma_malegislature.text", "52"),
    ):
        assert not catchup.match(module) and not free.match(module), module
        (line,) = [x for x in lines if f" -m {module} " in x and not x.startswith("#")]
        wait = "-n" if minute == "12" else "-w 300"
        assert line.startswith(f"{minute} * * * * flock {wait} /tmp/kestrel-state-text.lock ")
        assert "slot.sh" in line and line.endswith(f"--minutes 17 >> {line.split('>> ')[1]}")
    assert catchup.match("kestrel_ingest.text.listings")
    for module in ("kestrel_ingest.orders", "kestrel_ingest.people", "kestrel_ingest.fiscal"):
        assert catchup.match(module), module
