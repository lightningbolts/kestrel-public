"""Replay the recorded 2026 session through the real pipeline, in date order (K-05).

The fixtures hold, for each sampled bill, its final payloads and its history as of
2025-12-31 and as of each 2026 day it had an action (`asof/<day>.xml.gz`). The replay:

1. runs a backfill with the history as of 2025-12-31, for the bills that existed then
   (AGENTS.md rule 5: no events);
2. then, for each 2026 day in order, runs a replay run for the bills with an action that day,
   with the history as of that day;
3. then runs one last replay run with the final payloads, because a day's as-of file can lack
   lines the source entered later (decision 0003).

Only the history has a recorded copy per day. The other payloads are the final ones, so the
harness drops versions, votes, and hearings dated after the replay day. That keeps a vote
from appearing before its third reading.

Usage: python -m kestrel_ingest.adapters.wa_wslws.replay <fixture dir> <raw store dir>
(DATABASE_URL names the database; the run is a replay, so it is safe on a local copy only.)
"""

from __future__ import annotations

import gzip
import json
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.wa_wslws.adapter import WashingtonAdapter
from kestrel_ingest.adapters.wa_wslws.parse import TZ, biennium_identifier
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.adapter import RawObject
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import RunKind, finish_run, start_run
from kestrel_ingest.snapshot import BillSnapshot

BIENNIUM = "2025-26"
BEFORE_SESSION = date(2025, 12, 31)


class FixtureClient:
    """Serves recorded payloads by URL from manifest.json. Never touches the network: an
    unrecorded URL is an error. With `as_of` set, a bill's full-history URL is answered with
    the history recorded as of that day."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.manifest: dict[str, dict[str, Any]] = json.loads((root / "manifest.json").read_text())
        self.by_url = {m["url"]: rel for rel, m in self.manifest.items()}
        self.as_of: date | None = None

    def read(self, rel: str) -> bytes:
        data = (self.root / rel).read_bytes()
        return gzip.decompress(data) if rel.endswith(".gz") else data

    def history_days(self, number: int) -> list[date]:
        folder = self.root / BIENNIUM / str(number) / "asof"
        return sorted(date.fromisoformat(p.name[:10]) for p in folder.glob("*.xml.gz"))

    def numbers(self) -> list[int]:
        return sorted(int(p.name) for p in (self.root / BIENNIUM).iterdir() if p.is_dir())

    def get(self, url: str) -> Response:
        rel = self.by_url.get(url)
        if rel is None:
            raise LookupError(f"not recorded: {url}")
        if self.as_of is not None and rel.endswith("/history.xml"):
            number = int(rel.split("/")[1])
            days = [d for d in self.history_days(number) if d <= self.as_of]
            if not days:
                raise LookupError(f"no history for {number} as of {self.as_of}")
            rel = f"{BIENNIUM}/{number}/asof/{days[-1].isoformat()}.xml.gz"
        meta = self.manifest[rel]
        return Response(url, int(meta["http_status"]), meta.get("media_type"), self.read(rel))


class ReplayAdapter(WashingtonAdapter):
    """The Washington adapter with the replay day applied to the final payloads."""

    def __init__(self, client: FixtureClient) -> None:
        super().__init__(client, BIENNIUM)
        self.fixtures = client

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        day = self.fixtures.as_of
        snaps = super().parse(raw)
        if day is None:
            return snaps
        return [
            s.model_copy(
                update={
                    "versions": tuple(
                        v for v in s.versions if v.version_date is None or v.version_date <= day
                    ),
                    "votes": tuple(v for v in s.votes if v.voted_on <= day),
                    "hearings": tuple(h for h in s.hearings if h.starts_at.date() <= day),
                }
            )
            for s in snaps
        ]


@dataclass
class ReplayResult:
    runs: list[RunResult] = field(default_factory=list)

    @property
    def errors(self) -> list[dict[str, str]]:
        return [e for r in self.runs for e in r.errors]


def _run(
    conn: Any, adapter: ReplayAdapter, store: RawStore, kind: RunKind, numbers: Iterable[int]
) -> RunResult:
    run_id = start_run(conn, adapter.name, WA, kind)
    result = run_refs(
        conn, adapter, store, run_id, kind, [adapter.ref(n) for n in numbers], timezone=TZ
    )
    result.status = "partial" if result.errors else "succeeded"
    finish_run(conn, run_id, result.status, dict(result.counts), result.errors)
    return result


def existed_before_session(client: FixtureClient, number: int) -> bool:
    """A bill exists at the backfill point if its history as of 2025-12-31 has a line."""
    rel = f"{BIENNIUM}/{number}/asof/{BEFORE_SESSION.isoformat()}.xml.gz"
    return b"<LegislativeStatus>" in client.read(rel)


def replay_session(
    conn: Any, root: Path, store: RawStore, numbers: Iterable[int] | None = None
) -> ReplayResult:
    """Backfill to 2025-12-31, then every 2026 action day in order."""
    client = FixtureClient(root)
    adapter = ReplayAdapter(client)
    chosen = sorted(numbers) if numbers is not None else client.numbers()
    ensure_wa(conn, biennium_identifier(BIENNIUM))
    out = ReplayResult()
    client.as_of = BEFORE_SESSION
    out.runs.append(
        _run(
            conn,
            adapter,
            store,
            "backfill",
            [n for n in chosen if existed_before_session(client, n)],
        )
    )
    by_day: dict[date, list[int]] = {}
    for n in chosen:
        for d in client.history_days(n):
            if d > BEFORE_SESSION:
                by_day.setdefault(d, []).append(n)
    for day in sorted(by_day):
        client.as_of = day
        out.runs.append(_run(conn, adapter, store, "replay", by_day[day]))
    # The as-of files come from the history query's endDate, which filters on the source's
    # entry time: a file can lack some of its own day's lines, and the last action day is
    # complete only in the final history. A last run reads the final payloads.
    client.as_of = None
    out.runs.append(_run(conn, adapter, store, "replay", chosen))
    return out


def single_load(
    conn: Any, root: Path, store: RawStore, numbers: Iterable[int] | None = None
) -> ReplayResult:
    """The same backfill, then one replay run with every bill's final payloads. Its events
    must equal the day-by-day replay's."""
    client = FixtureClient(root)
    adapter = ReplayAdapter(client)
    chosen = sorted(numbers) if numbers is not None else client.numbers()
    ensure_wa(conn, biennium_identifier(BIENNIUM))
    out = ReplayResult()
    client.as_of = BEFORE_SESSION
    out.runs.append(
        _run(
            conn,
            adapter,
            store,
            "backfill",
            [n for n in chosen if existed_before_session(client, n)],
        )
    )
    client.as_of = None
    out.runs.append(_run(conn, adapter, store, "replay", chosen))
    return out


def main() -> int:
    import os

    import pg8000.dbapi

    from kestrel_ingest.pipeline.raw_store import LocalRawStore

    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    from kestrel_ingest.db import connect_kwargs

    conn = pg8000.dbapi.connect(**connect_kwargs(os.environ["DATABASE_URL"]))
    result = replay_session(conn, Path(sys.argv[1]), LocalRawStore(Path(sys.argv[2])))
    for r in result.runs:
        print(r.run_id, r.status, dict(r.counts))
    for e in result.errors:
        print("error", e, file=sys.stderr)
    return 1 if result.errors else 0


if __name__ == "__main__":
    sys.exit(main())
