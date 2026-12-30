"""What a slice was read from, kept in its cursor entry, for the loaders of K-1005 (decision 0887).

A year is read from several lists (Ohio's periods, Maryland's tables, Nevada's sessions). `rows` in
the entry holds how many rows each had, so that one that is gone, empty or much shorter than last
time refuses the year and the stored rows stay: a file cut between two lines looks whole, and the
shared layer's guard only stops the loss of a third.

A closed year changes rarely, so it is read once a quarter: by the first run of the quarter, which
is a weekly schedule's first Sunday, or the next run when that one fails."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import date
from typing import Any

from kestrel_ingest.lobbying.states.base import Report, Slice, SourceError

SHRINK = 0.05  # the part of a list that may go between two reads
SHRINK_ROWS = 5  # and how many rows of a short one
CLOSED_YEARS = 2  # full years after its last day that a slice is read once a quarter


def _quarter(day: date) -> str:
    return f"{day.year}-{(day.month + 2) // 3}"


def _closed(end: date, today: date) -> bool:
    return (end.year + CLOSED_YEARS, end.month, end.day) < (today.year, today.month, today.day)


def resting(last: Mapping[str, Any], end: date, today: date) -> bool:
    """A closed slice already read whole this quarter: nothing is asked of the source."""
    return "digest" in last and _closed(end, today) and last.get("checked") == _quarter(today)


def entry(rows: Mapping[str, int], end: date, today: date) -> dict[str, Any]:
    """A slice's cursor entry; only a closed one says when it was read."""
    return {"rows": dict(rows), **({"checked": _quarter(today)} if _closed(end, today) else {})}


def unchanged(digest: str, last: Mapping[str, Any], end: date, today: date) -> Slice | None:
    """The slice when its bytes are last time's, before anything is parsed."""
    if digest != last.get("digest"):
        return None

    def build() -> list[Report]:
        raise AssertionError("an unchanged slice is never built")

    return Slice(digest, entry(last.get("rows", {}), end, today), build)


def check_offered(
    slice_id: str, before: Mapping[str, int], offered: Iterable[str], allow_loss: bool
) -> None:
    gone = sorted({what for what, count in before.items() if count} - set(offered))
    if gone and not allow_loss:
        raise SourceError(f"{slice_id}: {', '.join(gone)} not offered; the stored rows stay")


def check_rows(
    slice_id: str, before: Mapping[str, int], now: Mapping[str, int], allow_loss: bool
) -> None:
    check_offered(slice_id, before, now, allow_loss)
    for what, count in now.items():
        had = before.get(what, 0)
        if allow_loss or not had:
            continue
        if not count:
            raise SourceError(f"{slice_id}: {what} is an empty list; the stored rows stay")
        if had - count > max(SHRINK_ROWS, had * SHRINK):
            raise SourceError(
                f"{slice_id}: {what} has {count} rows and had {had}, so it may be cut; the stored"
                " rows stay (--allow-loss applies it)"
            )


def keeping(marks: Iterable[str]) -> Callable[[str], bool] | None:
    """Keeps every stored row whose key starts with one of these."""
    starts = tuple(marks)
    return (lambda key: key.startswith(starts)) if starts else None
