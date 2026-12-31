"""K-403: between sessions an adapter runs at its idle pace, not once a day (decision 0461).

`fast.is_due` takes the pace (`idle_every`); each registry entry holds its own, 5 minutes unless
the entry says why it stays once a day; and every cron line starts its runner at least as often
as its pace. No database here; the Alabama split is in `test_k403_al_idle_split.py`.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast import registry
from kestrel_ingest.fast.registry import FAST_ADAPTERS, idle_every

CRONTAB = Path(__file__).resolve().parents[4] / "infra" / "cron" / "crontab"
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def due(ago: timedelta, *, session: bool = False, every: timedelta | None = None) -> bool:
    kw = {} if every is None else {"idle_every": every}
    return fast.is_due(
        has_cursor=True,
        backfill_open=False,
        checked_at=(NOW - ago).isoformat(),
        session=session,
        now=NOW,
        **kw,
    )


def test_out_of_session_the_idle_pace_decides() -> None:
    five = timedelta(minutes=5)
    assert fast.IDLE == five
    assert not due(timedelta(minutes=2), every=five)
    assert not due(timedelta(minutes=4), every=five)  # a 2-minute cron runs every 6 minutes
    assert not due(timedelta(minutes=4, seconds=29), every=five)
    # A start up to a tenth of the pace early counts, so a 5-minute cron never skips a start
    # that came a few seconds early.
    assert due(timedelta(minutes=4, seconds=30), every=five)
    assert due(timedelta(minutes=4, seconds=58), every=five)
    assert due(timedelta(minutes=5), every=five)
    assert due(timedelta(hours=3), every=five)
    hour = timedelta(hours=1)
    assert not due(timedelta(minutes=53), every=hour)
    assert due(timedelta(minutes=54), every=hour)


def test_once_a_day_is_unchanged() -> None:
    assert not due(timedelta(hours=2))  # the default pace is still once a day
    assert not due(timedelta(hours=2), every=fast.DAILY)
    assert not due(timedelta(hours=23, minutes=29), every=fast.DAILY)
    assert due(timedelta(hours=23, minutes=30), every=fast.DAILY)  # 30 minutes of slack


@pytest.mark.parametrize("every", [timedelta(minutes=5), fast.DAILY])
def test_in_session_and_with_no_cursor_every_start_runs(every: timedelta) -> None:
    assert due(timedelta(seconds=1), session=True, every=every)
    common = {"session": False, "now": NOW, "idle_every": every}
    assert fast.is_due(has_cursor=False, backfill_open=False, checked_at=None, **common)  # type: ignore[arg-type]
    checked = NOW.isoformat()
    assert fast.is_due(has_cursor=True, backfill_open=True, checked_at=checked, **common)  # type: ignore[arg-type]
    assert fast.is_due(has_cursor=True, backfill_open=False, checked_at=None, **common)  # type: ignore[arg-type]


# --- the registry ---------------------------------------------------------------------------------


def test_every_adapter_has_a_pace_and_a_slow_one_says_why() -> None:
    for a in FAST_ADAPTERS:
        assert idle_every(a.source) == a.idle_every
        assert a.idle_every >= fast.IDLE, a.source
        if a.idle_every != fast.IDLE:
            assert a.idle_reason, f"{a.source} keeps a slower idle pace with no reason"
        else:
            assert not a.idle_reason, f"{a.source} has a reason but the default pace"


def test_the_daily_list() -> None:
    daily = {a.source for a in FAST_ADAPTERS if a.idle_every == fast.DAILY}
    # Decision 0461's follow-up list was worked off by K-419 (decision 0477) and K-420
    # (decision 0478): each full sweep now runs once a day behind a cheap check.
    for source in ("wi-legis", "mn-revisor", "ne-legislature", "la-legis"):
        assert source not in daily
    # The cheap ones measured on 2026-12-03 run at the default pace.
    for source in ("ak-basis", "md-mgaleg", "ok-okhouse", "in-iga", "nd-legis", "hi-capitol"):
        assert idle_every(source) == fast.IDLE
    assert all(a.idle_reason for a in FAST_ADAPTERS if a.source in daily)


def test_an_unknown_source_keeps_once_a_day() -> None:
    assert idle_every("no-such-source") == fast.DAILY


# --- cron starts each runner often enough for its pace ---------------------------------------


def _field(spec: str, top: int) -> list[int]:
    out: set[int] = set()
    for part in spec.split(","):
        rng, _, step = part.partition("/")
        if rng == "*":
            lo, hi = 0, top - 1
        elif "-" in rng:
            lo, hi = (int(x) for x in rng.split("-"))
        else:
            lo = hi = int(rng)
            if step:
                hi = top - 1
        out.update(range(lo, hi + 1, int(step or 1)))
    return sorted(out)


# Jobs the archbox runs in place of the worker server, on the schedule their commented-out
# crontab line keeps (decision 0502: gc.nh.gov refuses the worker server's address).
ON_THE_ARCHBOX = {"kestrel_ingest.adapters.nh_gencourt.live"}


def cron_gaps() -> dict[str, timedelta]:
    """Module -> the longest wait between two of its cron starts, over a day."""
    starts: dict[str, set[int]] = {}
    for line in CRONTAB.read_text().splitlines():
        if line.startswith("# ") and any(f"python -m {x} " in line for x in ON_THE_ARCHBOX):
            line = line.removeprefix("# ")
        m = re.match(r"^([\d*][^ ]*) (\S+) \* \* \* .*python -m ([\w.]+)", line)
        if not m:
            continue
        minute, hour, module = m.groups()
        for h in _field(hour, 24):
            starts.setdefault(module, set()).update(h * 60 + x for x in _field(minute, 60))
    gaps = {}
    for module, at in starts.items():
        s = sorted(at)
        wrap = [s[0] + 1440 - s[-1]]
        steps = [b - a for a, b in zip(s, s[1:], strict=False)]
        gaps[module] = timedelta(minutes=max(steps + wrap))
    return gaps


def test_the_cron_parser() -> None:
    assert _field("*/5", 60)[:3] == [0, 5, 10]
    assert _field("4-59/15", 60) == [4, 19, 34, 49]
    assert _field("5,15", 60) == [5, 15]
    assert _field("2-59/5", 60)[-1] == 57


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[4] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_each_runner_starts_at_least_as_often_as_its_pace() -> None:
    gaps = cron_gaps()
    for a in FAST_ADAPTERS:
        assert a.module in gaps, f"{a.module} has no cron line"
        if a.idle_every < fast.DAILY:
            assert gaps[a.module] <= a.idle_every, (a.source, gaps[a.module], a.idle_every)


def test_the_registry_and_the_runner_share_the_paces() -> None:
    assert registry.IDLE == fast.IDLE
    assert registry.DAILY == fast.DAILY


def test_each_runner_passes_its_own_pace() -> None:
    src = Path(__file__).resolve().parents[2] / "src"
    for a in FAST_ADAPTERS:
        text = (src / (a.module.replace(".", "/") + ".py")).read_text()
        assert f'idle_every=idle_every("{a.source}")' in text, a.module
