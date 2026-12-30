"""The day's calendar-and-agenda bills, and rotations through the rest (decision 0151).

On a session day only the bills on that day's floor calendars and committee agendas can take a
floor or committee action, so a fast adapter reads those first on every poll and rotates
through every other bill as a backstop. This module holds the source-free part:

* `HotBills`: bills gathered by reason (a calendar, an agenda, a roll call), in the order they
  were added, each once, with a count per reason for the run's counts.
* `Rotation`: one pass through a sorted list of keys from a saved offset, so each poll picks up
  where the last one stopped. The caller saves `next_offset` in its cursor.
* `budgeted`: yields from tiers in order, each up to its own cap, and stops starting new ones
  once a time budget is spent (the bills already read stay read).

Decision 0151 names K-114 (Ohio) as the first user; Massachusetts (K-121) landed it first.

* `DayBills`: the bills on today's documents, kept in the adapter's cursor so a document is read
  again only when it is new today or its revision changed (Ohio, K-114; Wisconsin, K-129). A
  document that fails to read keeps the bills it named before, and the failure is listed in
  `errors`, so the run can go on and the next run tries again.

    day = DayBills(state.day, today)
    for key, revision in calendars:
        day.doc(key, revision, lambda: read_calendar(key))
    poll = day.bills()          # every bill on today's documents
    state.day = day.value()     # only today's documents, for the cursor
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass
class HotBills:
    keys: list[str] = field(default_factory=list)
    reasons: Counter[str] = field(default_factory=Counter)
    _seen: set[str] = field(default_factory=set)

    def add(self, reason: str, keys: Iterable[str]) -> None:
        for key in sorted(set(keys)):
            self.reasons[reason] += 1
            if key not in self._seen:
                self._seen.add(key)
                self.keys.append(key)

    def __contains__(self, key: object) -> bool:
        return key in self._seen

    def __len__(self) -> int:
        return len(self.keys)


@dataclass
class Rotation:
    """One pass through `keys` from `offset` (taken modulo the length), wrapping once."""

    keys: Sequence[str]
    offset: int = 0
    taken: int = 0

    def __iter__(self) -> Iterator[str]:
        n = len(self.keys)
        start = self.offset % n if n else 0
        for i in range(n):
            yield self.keys[(start + i) % n]
            # Counted once the caller comes back for the next key: a key pulled and then left
            # unread (the budget ran out) is the first one of the next pass.
            self.taken = i + 1

    @property
    def next_offset(self) -> int:
        n = len(self.keys)
        return (self.offset + self.taken) % n if n else 0


@dataclass(frozen=True)
class Tier:
    name: str
    keys: Iterable[str]
    cap: int
    budgeted: bool = True  # False: read even when the time budget is spent (the hot tier)


def budgeted(
    tiers: Sequence[Tier],
    *,
    clock: Callable[[], float],
    deadline: float,
    skip: set[str] | None = None,
    counts: Counter[str] | None = None,
) -> Iterator[tuple[str, str]]:
    """(tier name, key) from each tier in order, up to its cap, each key once across tiers. A
    budgeted tier starts no new key once `clock()` passes `deadline`."""
    seen = set(skip or ())
    for tier in tiers:
        taken = 0
        for key in tier.keys:
            if taken >= tier.cap or (tier.budgeted and clock() >= deadline):
                break
            if key in seen:
                continue
            seen.add(key)
            taken += 1
            if counts is not None:
                counts[f"read_{tier.name}"] += 1
            yield tier.name, key


class DayBills:
    def __init__(self, cached: dict[str, Any] | None, day: date) -> None:
        self.day = day.isoformat()
        old = cached or {}
        self._old: dict[str, dict[str, Any]] = (
            dict(old.get("docs") or {}) if old.get("day") == self.day else {}
        )
        self._docs: dict[str, dict[str, Any]] = {}
        self.read = 0  # documents read this run
        self.errors: list[dict[str, str]] = []

    def doc(self, key: str, revision: str, read: Callable[[], Iterable[str]]) -> None:
        """Note one of today's documents. `read` returns the bills it names, and is called
        only when the document is new today or its revision changed."""
        held = self._old.get(key)
        if held is not None and held.get("rev") == revision:
            self._docs[key] = held
            return
        try:
            bills = sorted(set(read()))
        except Exception as e:
            self.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
            if held is not None:
                self._docs[key] = held
            return
        self.read += 1
        self._docs[key] = {"rev": revision, "bills": bills}

    def bills(self) -> set[str]:
        return {b for d in self._docs.values() for b in d.get("bills") or []}

    def value(self) -> dict[str, Any]:
        return {"day": self.day, "docs": self._docs}
