"""The Maine Legislature's Bill Tracker backend (K-139, decision 0149 ME row).

The Bill Tracker (`legislature.maine.gov/billtracker/`) is a Breeze single-page app. It reads a
keyless OData service at `/backendLM/breeze/data/`, which robots.txt allows (only LawMakerWeb
and two old search pages are disallowed). The service is undocumented, so every URL the
adapter uses is built here, and `parse` checks every row it reads (decision 0149, rule 9).

* `Stamp`: one row per action ("stamp") on a legislative item, with an `StampID` that grows
  with each entry. Clerks backdate entries, so `StampDate` is not a cursor; the ID is.
* `Rollcall`: one row per roll call, with a growing `RollcallID`.
* `LegislativeItem`: a paper (an LD, a joint order, a communication). Only items with an LD
  number are bills. `$expand` brings its stamps, sponsors, and roll calls with member positions.
* `LegislativeSession`: the legislature behind each `SessionID` ('132nd Legislature').
* `Member`: member codes to names, for sponsors and roll call positions.

The service sends no ETag and no Last-Modified (checked 2026-11-26), so a poll cannot be a
conditional GET. A quiet poll is three small filtered reads.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from urllib.parse import quote

BASE = "https://legislature.maine.gov/backendLM/breeze/data"
FEED_PAGE = 500  # rows per Stamp or Rollcall read; a full page is read again from its last ID
ITEM_PAGE = 100  # bills per backfill page
BATCH = 25  # bills per LegislativeItem read in a live run
SWEEP = 25  # bills a live run in session reads again by item id, as a backstop (K-275)
ITEM_EXPAND = "Stamps,Sponsors,Rollcalls/RollcallDetails"


def _url(entity: str, **options: str | int) -> str:
    query = "&".join(f"${k}={quote(str(v), safe=chr(39) + ',()/')}" for k, v in options.items())
    return f"{BASE}/{entity}?{query}" if query else f"{BASE}/{entity}"


def stamps_after(stamp_id: int) -> str:
    return _url("Stamp", filter=f"StampID gt {stamp_id}", orderby="StampID", top=FEED_PAGE)


def rollcalls_after(rollcall_id: int) -> str:
    return _url(
        "Rollcall",
        filter=f"RollcallID gt {rollcall_id}",
        orderby="RollcallID",
        top=FEED_PAGE,
        select="RollcallID,LegislativeItemID,SessionID,Chamber,RollcallDateTime",
    )


def last_stamp() -> str:
    return _url("Stamp", orderby="StampID desc", top=1)


def last_rollcall() -> str:
    return _url(
        "Rollcall",
        orderby="RollcallID desc",
        top=1,
        select="RollcallID,LegislativeItemID,SessionID,Chamber,RollcallDateTime",
    )


GOVERNOR_FIELDS = "LegislativeItemID,SessionID,LDNum,GovernorAction,GovernorActionDate,Chapter"


def governor_since(day: date) -> str:
    """Bills with a governor's action dated on or after `day`. A signature or a law without
    signature changes only the item's own fields, never a stamp, so this is its change list."""
    return _url(
        "LegislativeItem",
        filter=f"LDNum gt 0 and GovernorActionDate ge datetime'{day.isoformat()}T00:00:00'",
        orderby="LegislativeItemID",
        select=GOVERNOR_FIELDS,
    )


def items_by_id(item_ids: Iterable[int]) -> str:
    """Up to BATCH bills by item id, with everything a snapshot needs. A paper with no LD number
    (a communication, an order, a confirmation) is not a bill and is not returned."""
    ids = sorted(set(item_ids))
    if not ids or len(ids) > BATCH:
        raise ValueError(f"between 1 and {BATCH} item ids, not {len(ids)}")
    either = " or ".join(f"LegislativeItemID eq {i}" for i in ids)
    return _url(
        "LegislativeItem",
        filter=f"({either}) and LDNum gt 0",
        orderby="LegislativeItemID",
        expand=ITEM_EXPAND,
    )


def session_items(session_id: int, after_item_id: int, top: int = ITEM_PAGE) -> str:
    """One backfill or sweep page: the next `top` bills of a session by item id. A short page
    is the last one."""
    return _url(
        "LegislativeItem",
        filter=f"SessionID eq {session_id} and LDNum gt 0 and LegislativeItemID gt {after_item_id}",
        orderby="LegislativeItemID",
        top=top,
        expand=ITEM_EXPAND,
    )


def sessions() -> str:
    return _url("LegislativeSession")


def members() -> str:
    return _url("Member")
