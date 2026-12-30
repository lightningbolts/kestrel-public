"""Recorded SOLAR API payloads for the K-114 tests (tests/fixtures/oh_solar).

Every file was recorded once on 2026-11-26 from `search-prod.lis.state.oh.us/api/v2/` for the
legislative day of 2026-11-18 (`python -m kestrel_ingest.adapters.oh_solar.record`). The tests
serve them through `SolarReplay` and never call the API (rule 14).

The source keeps no history, so the earlier states the change tests need are made here from the
recorded payloads, never recorded: a bill's actions cut at a moment (`cut_actions`), a version
taken out (`drop_versions`), or a bill left out of the list (`listing`).
"""

from __future__ import annotations

import gzip
import json
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.oh_solar import endpoints
from kestrel_ingest.adapters.oh_solar.fiscal import documents_url
from kestrel_ingest.http import Response

from fast.kit import Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "oh_solar"
GA = "general_assembly_136"
DAY = date(2026, 11, 18)
BILLS = ("sb120", "hb992", "hb405", "hb96", "hb10", "hr1", "hcr21", "hjr2", "hb1043", "sb2")
CALENDARS = (
    "house_calendar_11182026_02",
    "senate_calendar_11182026_01",
    "rules_calendar_11182026_01",
)


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def rows(name: str) -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = json.loads(fixture(name))
    return data


def listing(bills: tuple[str, ...] = BILLS, revnos: dict[str, int] | None = None) -> bytes:
    """The recorded legislation list, kept to the recorded bills (each row as recorded, or with
    another revno)."""
    out = []
    for row in rows("legislation.json"):
        if row["number"] in bills:
            out.append({**row, "revno": (revnos or {}).get(row["number"], row["revno"])})
    return json.dumps(out).encode()


def cut_actions(bill: str, until: datetime) -> bytes:
    """A bill's actions as they stood at `until`: later actions taken out."""
    kept = [
        a for a in rows(f"{bill}-actions.json") if datetime.fromisoformat(a["occurred"]) <= until
    ]
    return json.dumps(kept).encode()


def drop_versions(bill: str, *codes: str) -> bytes:
    """A bill's versions without these ('03_RH')."""
    kept = [
        v
        for v in rows(f"{bill}-versions.json")
        if f"{v['formatted_version']}_{v['version_id']}" not in codes
    ]
    return json.dumps(kept).encode()


class SolarReplay(ReplayHttp):
    """`ReplayHttp` that answers `accept_gzip` with a gzipped body, as the API does."""

    def get(  # type: ignore[override]
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        accept_gzip: bool = False,
    ) -> Response:
        resp = super().get(url, etag=etag, last_modified=last_modified)
        if accept_gzip and resp.status == 200:
            return replace(resp, body=gzip.compress(resp.body, mtime=0))
        return resp


def routes(
    *,
    list_body: bytes | None = None,
    bills: dict[str, dict[str, bytes]] | None = None,
) -> dict[str, Recorded]:
    """Every recorded URL. `bills` replaces a bill's parts ({'sb120': {'actions': ...}})."""
    out = {
        endpoints.assemblies(): Recorded(fixture("assemblies.json")),
        endpoints.legislation(GA): Recorded(list_body if list_body is not None else listing()),
        endpoints.legislators(GA): Recorded(fixture("legislators.json")),
    }
    for chamber in ("house", "senate"):
        out[endpoints.calendars(GA, chamber)] = Recorded(fixture(f"calendars-{chamber}.json"))
        out[endpoints.committee_meetings(GA, chamber, DAY)] = Recorded(
            fixture(f"meetings-{chamber}-{DAY.isoformat()}.json")
        )
    for cal in CALENDARS:
        out[f"{endpoints.API}/{GA}/calendars/{cal}/"] = Recorded(
            fixture(f"{cal}.pdf"), "application/pdf"
        )
    for bill in BILLS:
        given = (bills or {}).get(bill, {})
        out[endpoints.versions(GA, bill)] = Recorded(
            given.get("versions", fixture(f"{bill}-versions.json"))
        )
        out[endpoints.actions(GA, bill)] = Recorded(
            given.get("actions", fixture(f"{bill}-actions.json"))
        )
        out[endpoints.meetings(GA, bill)] = Recorded(
            given.get("meetings", fixture(f"{bill}-meetings.json"))
        )
        # The documents page, read with each bill for its fiscal notes (K-478).
        out[documents_url(GA, bill)] = Recorded(
            given.get("documents", fixture(f"{bill}-documents.html")), "text/html"
        )
    return out
