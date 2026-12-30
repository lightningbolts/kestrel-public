"""Independent source checks. Only public URLs enter storage."""

import json
import os
import time
import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kestrel_ingest.backfill.seed import BY_ABBR, US, jurisdiction_id
from kestrel_ingest.early_feeds.parse import (
    parse_de_passed,
    parse_ky_passed,
    parse_tx_passed,
    parse_wv_floor,
)
from kestrel_ingest.fast.lag_checks import CHECKS, NONE, Check, check_for, missing_key, urls_for
from kestrel_ingest.fast.live import raw_store
from kestrel_ingest.http import PoliteClient, RobotsDisallowed, live_user_agent
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.runs import finish_run, start_run, store_raw

from .feeds import Clocks, observations, timestamp


def jurisdiction(name: str) -> str:
    if name.lower() == "us":
        return US
    if name.startswith("ocd-jurisdiction/"):
        return name
    return jurisdiction_id(BY_ABBR[name.lower()])


EARLY_FEED_CHECKS: tuple[Check, ...] = (
    Check(
        "tx-tlo-passed",
        jurisdiction_id(BY_ABBR["tx"]),
        "conditional",
        ("https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=todaysbillspassed",),
    ),
    Check(
        "de-legis-passed",
        jurisdiction_id(BY_ABBR["de"]),
        "conditional",
        (
            "https://legis.delaware.gov/RSSFeeds/HousePassedLegislation",
            "https://legis.delaware.gov/RSSFeeds/SenatePassedLegislation",
        ),
    ),
    Check(
        "ky-lrc-passed",
        jurisdiction_id(BY_ABBR["ky"]),
        "conditional",
        ("https://apps.legislature.ky.gov/record/{yy}rs/passed_both_houses.html",),
    ),
    Check(
        "wv-wvlegis-floor",
        jurisdiction_id(BY_ABBR["wv"]),
        "conditional",
        (
            "https://www.wvlegislature.gov/Bill_Status/floor_activity.cfm"
            "?year={year}&sessiontype=RS&btype=bill&orig=&step=",
        ),
    ),
)


def checks(jid: str | None, source: str | None, url: str | None) -> list[Check]:
    available = [
        c
        for c in (*CHECKS, *EARLY_FEED_CHECKS)
        if (not jid or c.jurisdiction_id == jid)
        and (not source or c.source == source)
        and c.kind != NONE
        and not missing_key(c)
    ]
    if url and jid:
        return [Check(source or "openstates", jid, "conditional", (url,))]
    return [
        replace(
            c,
            urls=(
                *c.urls,
                "https://wslwebservices.leg.wa.gov/LegislationService.asmx/"
                "GetLegislationIntroducedSince?sinceDate={today:%Y-%m-%d}",
            ),
        )
        if c.source == "wa-wslws"
        else c
        for c in available
    ]


def parse(source: str, body: bytes, modified: str | None = None) -> dict[str, Clocks]:
    today = datetime.now(UTC).date()
    if source == "tx-tlo-passed":
        return {"ref:" + h.source_ref: Clocks() for h in parse_tx_passed(body, today)}
    if source == "de-legis-passed":
        chamber = "de-upper" if b"Senate" in body[:500] else "de-lower"
        return {"ref:" + h.source_ref: Clocks() for h in parse_de_passed(body, chamber, today)}
    if source == "ky-lrc-passed":
        return {"ref:" + h.source_ref: Clocks() for h in parse_ky_passed(body, today)}
    if source == "wv-wvlegis-floor":
        return {"ref:" + h.source_ref: Clocks() for h in parse_wv_floor(body)}
    check = check_for(source)
    if check and check.items:
        return {"ref:" + key: Clocks(timestamp(value)) for key, value in check.items(body)}
    return observations(source, body, modified)


def observe(
    conn: Any,
    jid: str,
    source: str,
    url: str,
    body: bytes,
    at: datetime,
    raw_id: int | None = None,
    modified: str | None = None,
    feed: str | None = None,
) -> int:
    items = parse(source, body, modified)
    cur = conn.cursor()
    # Serialize concurrent first checks. Empty feeds establish a baseline too.
    cur.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))", (jid + source,))
    cur.execute(
        """select exists(select 1 from ingest.latency_probes
       where jurisdiction_id=%s and adapter=%s and feed=%s and status<>'failed')""",
        (jid, source, feed or url),
    )
    ready = cur.fetchone()[0]
    data = [dict(fingerprint=k, reported=v.reported, actual=v.actual) for k, v in items.items()]
    if not ready and not data:
        data = [dict(fingerprint="empty", reported=None, actual=None)]
    cur.execute(
        """insert into ingest.latency_probes
      (jurisdiction_id,adapter,source_url,feed,raw_object_id,checked_at,status,
       source_posted_at,fingerprint,source_reported_at,occurred_at)
      select %s,%s,%s,%s,%s,%s,%s,%s,fingerprint,reported,actual
      from jsonb_to_recordset(%s::jsonb) x(fingerprint text,reported timestamptz,actual timestamptz)
      on conflict do nothing""",
        (
            jid,
            source,
            url,
            feed or url,
            raw_id,
            at,
            "seen" if ready else "baseline",
            at if ready else None,
            json.dumps(data, default=str),
        ),
    )
    count = int(cur.rowcount)
    conn.commit()
    return count if ready else 0


def replay(
    conn: Any, jid: str, source: str, url: str, files: list[Path], at: datetime | None
) -> None:
    seen: set[str] = set()
    for index, path in enumerate(files):
        body = path.read_bytes()
        when = at or datetime.fromtimestamp(path.stat().st_mtime, UTC)
        if conn is None:
            items = parse(source, body)
            print(
                json.dumps(
                    {
                        "file": str(path),
                        "items": len(items),
                        "new": sorted(items.keys() - seen) if index else [],
                    }
                )
            )
            seen.update(items)
        else:
            print(observe(conn, jid, source, url, body, when))


class Sentinel(PoliteClient):
    def _own(self, host: str) -> float:
        # Even a fast-adapter exception must not speed up the independent sentinel.
        return max(1.0, super()._own(host))


def _due_path() -> Path | None:
    rate_dir = os.getenv("KESTREL_RATE_DIR")
    return Path(rate_dir) / "benchmark-probe-due.json" if rate_dir else None


def _load_due() -> dict[str, float]:
    path = _due_path()
    if not path or not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text())
        return {str(k): float(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_due(due: dict[str, float]) -> None:
    path = _due_path()
    if not path:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(due))
    except OSError:
        pass


def poll(conn: Any, selected: list[Check], every: int | None, hours: float | None = None) -> None:
    if not selected:
        raise ValueError("No configured check. Supply --jurisdiction, --source and --url.")
    if conn is None:
        for check in selected:
            for public, _ in urls_for(check, datetime.now(UTC)):
                print(check.source, public)
        return
    client = Sentinel(live_user_agent())
    store = raw_store()
    due: dict[str, float] = _load_due()
    deadline = time.time() + hours * 3600 if hours is not None else None
    while True:
        if deadline is not None and time.time() >= deadline:
            return
        for check in selected:
            if deadline is not None and time.time() >= deadline:
                return
            source, jid = check.source, check.jurisdiction_id
            if time.time() < due.get(source, 0):
                continue
            for index, (public, url) in enumerate(urls_for(check, datetime.now(UTC))):
                feed = check.urls[index] if check.urls else source
                run = start_run(conn, "latency-probe", jid, "live")
                raw_id = None
                try:
                    response = client.head(url) if check.method == "head" else client.get(url)
                    at = datetime.now(UTC)
                    part = RawPart(
                        "feed", public, at, response.status, response.media_type, response.body
                    )
                    raw = RawObject(RawRef("latency-probe", public), (part,))
                    raw_id = store_raw(conn, store, run, raw)["feed"]
                    if response.status != 200:
                        raise OSError(response.status)
                    count = observe(
                        conn,
                        jid,
                        source,
                        public,
                        response.body,
                        at,
                        raw_id,
                        response.last_modified,
                        feed,
                    )
                except (OSError, RobotsDisallowed, ValueError, ET.ParseError) as exc:
                    conn.rollback()
                    conn.cursor().execute(
                        """insert into ingest.latency_probes
                        (jurisdiction_id,adapter,source_url,feed,raw_object_id,checked_at,status)
                        values (%s,%s,%s,%s,%s,now(),'failed')""",
                        (jid, source, public, feed, raw_id),
                    )
                    finish_run(conn, run, "failed", {}, [{"error": type(exc).__name__}])
                    print(source, "failed", type(exc).__name__, flush=True)
                    due[source] = time.time() + 600
                    break
                else:
                    finish_run(conn, run, "succeeded", {"new": count}, [])
                    print(source, count, flush=True)
            due[source] = max(
                due.get(source, 0), time.time() + max(10, every or 0, check.min_every or 0)
            )
            _save_due(due)
        if every is None:
            return
        wait = max(0.0, min(due.values()) - time.time())
        if deadline is not None:
            remaining = deadline - time.time()
            if remaining <= 0:
                return
            wait = min(wait, remaining)
        time.sleep(wait)
