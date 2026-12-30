"""Grouped reads of a Socrata (data.<state>.gov) dataset, for the state lobbying loaders.

`$group` makes the server drop the columns a loader does not use and the rows that repeat, and
`$order` over the same columns gives the same pages for the same data, so an unchanged dataset
has the same bytes. There is no `:updated_at` watermark: Colorado and Illinois rewrite every row
each day, and a removed row never shows in a watermark read (decision 0861).

Each group also gives the number of source rows it stands for. The dataset's own row count and sums
under the same filter must equal what the pages add up to, or the read fails: a short page, a lost
one, or a dataset rewritten between two pages never passes for removed reports."""

from __future__ import annotations

import json
from collections.abc import Sequence
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from kestrel_ingest.lobbying.states.base import Fetcher, SourceError

PAGE = 50000
ROWS = "source_rows"


def _sums(sums: Sequence[str]) -> list[str]:
    return [*(f"sum({c}) as {c}" for c in sums), f"count(*) as {ROWS}"]


def totals_url(host: str, dataset: str, sums: Sequence[str], where: str) -> str:
    params = {"$select": ",".join(_sums(sums)), "$where": where}
    return f"https://{host}/resource/{dataset}.json?{urlencode(params)}"


def url(
    host: str, dataset: str, group: Sequence[str], sums: Sequence[str], where: str,
    offset: int, limit: int,
) -> str:  # fmt: skip
    select = [*group, *_sums(sums)]
    params = {
        "$select": ",".join(select),
        "$where": where,
        "$group": ",".join(group),
        "$order": ",".join(group),
        "$limit": str(limit),
        "$offset": str(offset),
    }
    return f"https://{host}/resource/{dataset}.json?{urlencode(params)}"


def _rows(dataset: str, body: bytes) -> list[dict[str, Any]]:
    rows = json.loads(body)
    if not isinstance(rows, list):
        raise SourceError(f"{dataset}: not a row list: {str(rows)[:200]}")
    return rows


def _add(rows: Sequence[dict[str, Any]], columns: Sequence[str]) -> dict[str, Decimal]:
    return {c: sum((Decimal(str(r.get(c) or 0)) for r in rows), Decimal(0)) for c in columns}


def read(
    fetch: Fetcher, host: str, dataset: str, group: Sequence[str], sums: Sequence[str],
    where: str, limit: int = PAGE,
) -> tuple[list[tuple[list[dict[str, Any]], int]], list[bytes]]:  # fmt: skip
    """Every page's rows with the raw object that holds them, and the page bodies."""
    columns = [ROWS, *sums]

    def totals() -> dict[str, Decimal]:
        rows = _rows(dataset, fetch.get(totals_url(host, dataset, sums, where)).body)
        if len(rows) != 1 or ROWS not in rows[0]:
            raise SourceError(f"{dataset}: no row count: {str(rows)[:200]}")
        return _add(rows, columns)

    want = totals()
    pages: list[tuple[list[dict[str, Any]], int]] = []
    bodies: list[bytes] = []
    offset = 0
    while True:
        got = fetch.get(url(host, dataset, group, sums, where, offset, limit))
        rows = _rows(dataset, got.body)
        pages.append((rows, got.raw_id))
        bodies.append(got.body)
        if len(rows) < limit:
            break
        offset += limit
    read = [row for rows, _ in pages for row in rows]
    have = _add(read, columns)
    if have != want or (len(pages) > 1 and totals() != want):
        said = ", ".join(f"{c} {have[c]} of {want[c]}" for c in columns)
        raise SourceError(f"{dataset}: the pages do not add up to the dataset: {said}")
    if len({tuple(row.get(c) for c in group) for row in read}) != len(read):
        raise SourceError(f"{dataset}: a group came twice: the dataset changed between pages")
    return pages, bodies
