"""Record the Maine fixtures once (AGENTS.md rule 14, K-139).

    python -m kestrel_ingest.adapters.me_legislature.record <out dir>

The Legislature is out of session (the 132nd adjourned sine die on 2026-04-29; the 133rd
convenes 2026-12-02), so the fixtures replay the end of the 132nd's second regular session
(decision 0149, rule 7). Every body below is a real response of the Bill Tracker backend. The
runner's own URLs would return the whole legislature, so most fixtures answer a narrower real
query that stands in for the runner's URL:

* the backfill happens on 2026-04-14, after stamp STAMP_AS_OF and roll call ROLLCALL_AS_OF;
* the live run happens on 2026-04-30;
* both see only the bills in ITEMS (LD 127, LD 323, and one communication that is not a bill).

`manifest.json` maps each runner URL to its fixture file and the real URL that was read. One
fixture is derived, not read: `backfill-page.json` is the real read of the two bills with the
stamps and roll calls after the backfill's cursor, and the governor's action dated after
2026-04-14, taken out. That is the bills as the backfill would have seen them; it is the
"before" half of the change-detection pair, and the real read is the "after" half.

`--initiated <out dir>` records one more fixture (K-374, decision 0444): the two citizen-
initiated bills (paper type IB) that a run met, LD 1149 and LD 2239, read by item id as a live
run reads them.

Requests go through PoliteClient: robots.txt, 1 request per second, the rule 13 User-Agent.
Tests read these files and never call the backend.
"""

from __future__ import annotations

import gzip
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.me_legislature import endpoints
from kestrel_ingest.adapters.me_legislature.endpoints import _url
from kestrel_ingest.http import PoliteClient, live_user_agent

SESSION_ID = 16  # the 132nd Legislature
STAMP_AS_OF = 339803  # LD 127's House stamp of 2026-04-14, 8:27 PM (roll call 819)
ROLLCALL_AS_OF = 15978  # House roll call 819, on LD 127
BACKFILL_DAY = date(2026, 4, 14)
LIVE_DAY = date(2026, 4, 30)
LD_127 = 280095566  # died between the bodies at sine die; stamps and roll calls after the cursor
LD_323 = 280096134  # law without the Governor's signature on 2026-04-26; no stamp after
COMMUNICATION = 280105255  # a House communication (no LD number): not a bill
ITEMS = (LD_127, LD_323, COMMUNICATION)
BILLS = (LD_127, LD_323)
LD_1149 = 280097656  # IB: a citizen-initiated bill (K-374)
LD_2239 = 280102063  # IB: met by the 2026-11-29 backfill (K-374)
INITIATED = (LD_1149, LD_2239)


def _among(ids: tuple[int, ...]) -> str:
    return "(" + " or ".join(f"LegislativeItemID eq {i}" for i in ids) + ")"


def plan() -> list[tuple[str, str, str]]:
    """(fixture name, the runner's URL, the real URL read for it)."""
    rc_select = "RollcallID,LegislativeItemID,SessionID,Chamber,RollcallDateTime"
    backfill_since = BACKFILL_DAY - _window()
    live_since = LIVE_DAY - _window()
    governor = endpoints.GOVERNOR_FIELDS
    out = [
        ("sessions", endpoints.sessions(), endpoints.sessions()),
        ("members", endpoints.members(), endpoints.members()),
        (
            "last-stamp",
            endpoints.last_stamp(),
            _url("Stamp", filter=f"StampID le {STAMP_AS_OF}", orderby="StampID desc", top=1),
        ),
        (
            "last-rollcall",
            endpoints.last_rollcall(),
            _url(
                "Rollcall",
                filter=f"RollcallID le {ROLLCALL_AS_OF}",
                orderby="RollcallID desc",
                top=1,
                select=rc_select,
            ),
        ),
        (
            "governor-backfill",
            endpoints.governor_since(backfill_since),
            _url(
                "LegislativeItem",
                filter=f"LDNum gt 0 and GovernorActionDate ge datetime'{backfill_since}T00:00:00'"
                f" and GovernorActionDate le datetime'{BACKFILL_DAY}T23:59:59'"
                f" and {_among(BILLS)}",
                orderby="LegislativeItemID",
                select=governor,
            ),
        ),
        (
            "stamps-live",
            endpoints.stamps_after(STAMP_AS_OF),
            _url(
                "Stamp",
                filter=f"StampID gt {STAMP_AS_OF} and {_among(ITEMS)}",
                orderby="StampID",
                top=endpoints.FEED_PAGE,
            ),
        ),
        (
            "rollcalls-live",
            endpoints.rollcalls_after(ROLLCALL_AS_OF),
            _url(
                "Rollcall",
                filter=f"RollcallID gt {ROLLCALL_AS_OF} and {_among(ITEMS)}",
                orderby="RollcallID",
                top=endpoints.FEED_PAGE,
                select=rc_select,
            ),
        ),
        (
            "governor-live",
            endpoints.governor_since(live_since),
            _url(
                "LegislativeItem",
                filter=f"LDNum gt 0 and GovernorActionDate ge datetime'{live_since}T00:00:00'"
                f" and {_among(BILLS)}",
                orderby="LegislativeItemID",
                select=governor,
            ),
        ),
        ("items-live", endpoints.items_by_id(ITEMS), endpoints.items_by_id(ITEMS)),
    ]
    return out


def _window() -> Any:
    from kestrel_ingest.adapters.me_legislature.live import GOVERNOR_WINDOW

    return GOVERNOR_WINDOW


def as_of(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The bills as the backfill saw them: no stamp after STAMP_AS_OF, no roll call after
    ROLLCALL_AS_OF, and no governor's action dated after BACKFILL_DAY."""
    out = []
    for item in items:
        item = dict(item)
        item["Stamps"] = [s for s in item["Stamps"] if s["StampID"] <= STAMP_AS_OF]
        item["Rollcalls"] = [r for r in item["Rollcalls"] if r["RollcallID"] <= ROLLCALL_AS_OF]
        acted = item.get("GovernorActionDate")
        if acted and datetime.fromisoformat(acted).date() > BACKFILL_DAY:
            item["GovernorAction"] = item["GovernorActionDate"] = item["Chapter"] = None
        out.append(item)
    return out


def write(path: Path, body: bytes) -> None:
    path.write_bytes(gzip.compress(body, mtime=0))


def record_initiated(out: Path) -> int:
    """K-374: the two IB items, as one live-run read by item id."""
    out.mkdir(parents=True, exist_ok=True)
    url = endpoints.items_by_id(INITIATED)
    resp = PoliteClient(live_user_agent()).get(url)
    print(f"initiated: HTTP {resp.status}, {len(resp.body)} bytes")
    if resp.status != 200:
        return 1
    write(out / "initiated.json.gz", resp.body)
    manifest = {"initiated": {"runner_url": url, "read": url}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "--initiated":
        return record_initiated(Path(argv[1]))
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    manifest: dict[str, dict[str, str]] = {}
    bodies: dict[str, bytes] = {}
    for name, runner_url, real_url in plan():
        resp = client.get(real_url)
        print(
            f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        if resp.status != 200:
            return 1
        bodies[name] = resp.body
        write(out / f"{name}.json.gz", resp.body)
        manifest[name] = {"runner_url": runner_url, "read": real_url}
    # The backfill page: the two bills as of the backfill (derived from the real read above).
    bills = [i for i in json.loads(bodies["items-live"]) if i["LegislativeItemID"] in BILLS]
    page = json.dumps(as_of(bills), ensure_ascii=False).encode()
    write(out / "backfill-page.json.gz", page)
    manifest["backfill-page"] = {
        "runner_url": endpoints.session_items(SESSION_ID, 0),
        "read": endpoints.items_by_id(ITEMS) + " (as of the backfill: see record.as_of)",
    }
    # The quiet poll after the live run: nothing newer for these items.
    stamps = json.loads(bodies["stamps-live"])
    rollcalls = json.loads(bodies["rollcalls-live"])
    for name, entity, key, last, select in (
        ("stamps-quiet", "Stamp", "StampID", max(s["StampID"] for s in stamps), None),
        ("rollcalls-quiet", "Rollcall", "RollcallID", max(r["RollcallID"] for r in rollcalls), 1),
    ):
        options: dict[str, str | int] = {
            "filter": f"{key} gt {last} and {_among(ITEMS)}",
            "orderby": key,
            "top": endpoints.FEED_PAGE,
        }
        if select:
            options["select"] = "RollcallID,LegislativeItemID,SessionID,Chamber,RollcallDateTime"
        real_url = _url(entity, **options)
        resp = client.get(real_url)
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes")
        if resp.status != 200:
            return 1
        write(out / f"{name}.json.gz", resp.body)
        runner = (
            endpoints.stamps_after(last) if entity == "Stamp" else endpoints.rollcalls_after(last)
        )
        manifest[name] = {"runner_url": runner, "read": real_url}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
