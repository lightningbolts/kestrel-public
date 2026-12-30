"""Illinois Secretary of State lobbying registrations on data.illinois.gov (daily): who lobbies
for whom each registration year. No money and no bills, so a report is one registered entity,
client and year with both left empty. An entity with client id 0 lobbies for itself. The file's
addresses, phones and emails are never asked for."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from kestrel_ingest.lobbying.states import socrata
from kestrel_ingest.lobbying.states.base import Fetcher, Report, Slice, digest_of

HOST = "data.illinois.gov"
DATASET = "9xbi-x7x8"
GROUP = ["ent_reg_year", "ent_id", "ent_name", "client_id", "client_name"]
VERSION = "il-1"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


@dataclass
class Illinois:
    abbr: str = "il"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:il/government"
    source: str = "il-sos-lobby"
    page: int = socrata.PAGE
    only: str = ""

    def filing(self, source_key: str) -> str:
        """One entity's registration for the year: only the client is left out of the key."""
        return source_key.rpartition(":")[0]

    def slices(self, floor: int, today: date) -> list[str]:
        # Registrations for the next year open before it starts.
        return [str(y) for y in range(floor, today.year + 2)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice:
        where = f"ent_reg_year = '{slice_id}'" + (f" and ({self.only})" if self.only else "")
        pages, bodies = socrata.read(fetch, HOST, DATASET, GROUP, [], where, self.page)
        return Slice(digest_of(VERSION, *bodies), {}, lambda: self._build(slice_id, pages))

    def _build(self, slice_id: str, pages: list[tuple[list[dict[str, Any]], int]]) -> list[Report]:
        start, end = self.period(slice_id)
        out: dict[str, Report] = {}
        for rows, raw_id in pages:
            for row in rows:
                entity, name = _text(row.get("ent_id")), _text(row.get("ent_name"))
                client_id = _text(row.get("client_id"))
                own = client_id in ("", "0")
                client = name if own else _text(row.get("client_name"))
                if not entity or not name or not client:
                    continue
                key = f"il:{slice_id}:{entity}:{client_id or '0'}"
                out.setdefault(
                    key,
                    Report(
                        key, entity, name, client, start, end, f"https://{HOST}/d/{DATASET}",
                        client_state_id=None if own else client_id, raw_id=raw_id,
                    ),
                )  # fmt: skip
        return list(out.values())
