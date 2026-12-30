"""Measure, per source, how much of the delay is ours and how much is the source's (K-760).

    python -m kestrel_ingest.fast.lag_probe --hours 8 [--every 15] [--out PATH] [--only s,...]

It reads the cheap change checks in `fast.lag_checks` through one shared `PoliteClient`
(robots.txt, the rule 13 User-Agent, at least one request a second per host), and writes one
JSON line per check to `--out` (default `/var/log/kestrel/lag-probe.jsonl`). It opens no
`ingest.runs` row, writes no table and puts nothing in R2: this task builds the measuring tool,
not a pipeline run. A 429 or 503 backs that host off by 30 s, 60 s, 120 s, then 5 minutes.

`PoliteClient` retries a 429 itself, up to three times (10 s, 30 s, 60 s), before the probe's
own backoff sees it. Those retries block every source, because all checks share one client;
the probe's backoff below applies only after the client gives the 429 back.

Each check runs only while `fast.live.in_session` says the jurisdiction is in session. The
session cache is read through one read-only `LeasedConnection`, refreshed every 10 minutes and
released in between. The day `in_session` gets is the jurisdiction's own (rule 7), and so is
every `{today}` a URL expands, so an evening floor session does not roll over at 00:00 UTC.
Congress is in session while `in_session` says so, as for the federal adapters. A keyed source
whose key is missing prints a note and is skipped, never failed. A check with a `min_every`
runs no faster than that, for a large file a poll cannot keep re-downloading.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from kestrel_ingest import db
from kestrel_ingest.adapters.us_house_floor.parse import parse_floor
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.lag_checks import (
    CHECKS,
    CONDITIONAL,
    FEED_HEAD,
    Check,
    local_day,
    missing_key,
    urls_for,
)
from kestrel_ingest.http import PoliteClient, Response, live_user_agent
from kestrel_ingest.lease import LeasedConnection

DEFAULT_OUT = "/var/log/kestrel/lag-probe.jsonl"
MIN_EVERY = 10  # seconds; a faster poll would itself become the thing being measured
SESSION_EVERY = 600  # seconds between reads of the in-session cache
BACKOFF = (30.0, 60.0, 120.0, 300.0)  # a 429 or 503, accumulating per host
TZ_EASTERN = ZoneInfo("America/New_York")  # the House Clerk's floor times are Eastern


class Fetcher:
    """What the probe needs from a client: a GET, or a HEAD for a file that has only a stamp."""

    def get(self, url: str, *args: Any, **kw: Any) -> Response:
        raise NotImplementedError

    def head(self, url: str) -> Response:
        raise NotImplementedError


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat()


def _http_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        found = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo is not None else found.replace(tzinfo=UTC)


def _newest_item(body: bytes) -> tuple[str | None, datetime | None]:
    """The newest item's id and its own time from an RSS, Atom, JSON or vote-menu payload."""
    if not body:
        return None, None
    head = body[:1].lstrip()
    if head in (b"{", b"["):
        try:
            data = json.loads(body)
        except ValueError:
            return None, None
        items = data if isinstance(data, list) else data.get("events") or data.get("posts") or []
        if not isinstance(items, list) or not items:
            return None, None
        item = items[0]
        if not isinstance(item, dict):
            return None, None
        found = item.get("id") or item.get("guid") or item.get("link")
        raw = (
            item.get("modified_gmt")
            or item.get("date_gmt")
            or item.get("modified")
            or item.get("date")
            or item.get("start_date")
        )
        return (str(found) if found is not None else None), _when(str(raw) if raw else None)
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None, None
    candidates = [el for el in root.iter() if el.tag.rsplit("}", 1)[-1] in ("item", "entry")]
    if not candidates:
        return None, None
    item = candidates[0]
    found = None
    when = None
    for tag in ("guid", "id", "link"):
        el = next((c for c in item.iter() if c.tag.rsplit("}", 1)[-1] == tag), None)
        if el is not None:
            found = ((el.text or "") or (el.get("href") or "")).strip() or found
            if found:
                break
    for tag in ("pubDate", "published", "updated", "date"):
        el = next((c for c in item.iter() if c.tag.rsplit("}", 1)[-1] == tag), None)
        text = (el.text or "").strip() if el is not None else ""
        if text:
            when = _when(text)
            if when is not None:
                break
    return found, when


def _when(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        found = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return _http_date(raw)
    return found if found.tzinfo is not None else found.replace(tzinfo=UTC)


def _house_floor_time(body: bytes) -> datetime | None:
    """The latest action time in the House Clerk's floor file, Eastern, as a UTC instant. The
    adapter's own parser reads the file, so the probe and the run agree on the times."""
    try:
        day = parse_floor(body)
    except (ET.ParseError, ValueError):
        return None
    if not day.actions:
        return None
    latest = max(action.acted_at for action in day.actions)
    return latest.replace(tzinfo=TZ_EASTERN).astimezone(UTC)


def _zip_stamp(disposition: str | None) -> datetime | None:
    """The export time in a Content-Disposition file name (Pennsylvania's zip, decision 0225)."""
    if not disposition:
        return None
    digits = "".join(ch if ch.isdigit() else " " for ch in disposition).split()
    for run in digits:
        for size, fmt in ((14, "%Y%m%d%H%M%S"), (12, "%Y%m%d%H%M")):
            if len(run) == size:
                try:
                    return datetime.strptime(run, fmt).replace(tzinfo=UTC)
                except ValueError:
                    pass
    return None


def _newest_change(
    pairs: Iterable[tuple[str, str | None]],
) -> tuple[str | None, datetime | None]:
    """The newest item in a check's (digest, time) list. A missing or unreadable time sorts
    below any real one, so an absent stamp never wins."""
    newest_id: str | None = None
    newest_at: datetime | None = None
    newest_key: datetime | None = None
    for item_id, raw in pairs:
        at = _when(raw)
        key = at or datetime.min.replace(tzinfo=UTC)
        if newest_key is None or key >= newest_key:
            newest_key, newest_id, newest_at = key, item_id, at
    return newest_id, newest_at


def source_time(check: Check, resp: Response, item: datetime | None) -> datetime | None:
    if check.items is not None:
        return item
    if check.timestamp == "last_modified":
        return _http_date(resp.last_modified)
    if check.timestamp == "feed_pubdate":
        return item
    if check.timestamp == "house_floor_actions":
        return _house_floor_time(resp.body)
    if check.timestamp == "zip_stamp":
        return _zip_stamp(resp.disposition)
    return None


def read_only(url: str) -> Any:
    """One connection whose later transactions the server refuses to let write. `session=True`
    keeps the session pooler, so the session-level setting is not lost to a transaction pooler
    that gives the next statement another server connection."""
    conn = db.connect(url, session=True)
    conn.cursor().execute("set session characteristics as transaction read only")
    conn.commit()
    return conn


class Probe:
    """The poller, with its state kept in memory: no table, no cursor, no R2 (decision 0725)."""

    def __init__(
        self,
        *,
        fetcher: Fetcher | None = None,
        checks: Iterable[Check] = CHECKS,
        every: int = 15,
        out: str | Path = DEFAULT_OUT,
        session_lookup: Callable[[str, datetime], bool] | None = None,
        connect_url: str | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.fetcher = fetcher
        self.checks = tuple(c for c in checks if c.kind != "none")
        self.skipped = [c for c in checks if c.kind == "none"]
        self.every = max(MIN_EVERY, int(every))
        self.out = Path(out)
        self.session_lookup = session_lookup
        self.connect_url = connect_url
        self.clock = clock
        self.sleep = sleep
        self.now = now
        self._last_run: dict[str, float] = {}
        self._sessions: dict[str, bool] = {}
        self._session_at = float("-inf")
        self._lease: LeasedConnection | None = None
        self._previous: dict[tuple[str, int], dict[str, Any]] = {}
        self._backoff: dict[str, tuple[int, float]] = {}
        self._key_notes: set[str] = set()
        self._last_host: dict[str, float] = {}

    # --- source time and change detection ---------------------------------------------------

    def _host(self, url: str) -> str:
        return urlsplit(url).hostname or ""

    def _backed_off(self, url: str) -> bool:
        entry = self._backoff.get(self._host(url))
        return entry is not None and self.clock() < entry[1]

    def _failed(self, url: str) -> None:
        host = self._host(url)
        tries, until = self._backoff.get(host, (0, 0.0))
        delay = BACKOFF[min(tries, len(BACKOFF) - 1)]
        self._backoff[host] = (tries + 1, max(until, self.clock() + delay))

    def _ok(self, url: str) -> None:
        self._backoff.pop(self._host(url), None)

    def _guarded(self) -> list[Check]:
        out = []
        for check in self.checks:
            key = missing_key(check)
            if key is not None:
                if check.source not in self._key_notes:
                    print(f"{check.source}: skipped, {key} is not set", file=sys.stderr)
                    self._key_notes.add(check.source)
                continue
            out.append(check)
        return out

    # --- the in-session cache ---------------------------------------------------------------

    def _refresh_sessions(self, now: datetime) -> None:
        try:
            if self.session_lookup is not None:
                self._sessions = {
                    j: bool(self.session_lookup(j, now))
                    for j in {c.jurisdiction_id for c in self.checks}
                }
                return
            url = self.connect_url or fast.normalizer_url()
            if self._lease is None:
                self._lease = LeasedConnection(lambda: read_only(url), grace=5.0)
            try:
                self._sessions = {
                    j: fast.in_session(self._lease, j, local_day(now, j).date())
                    for j in {c.jurisdiction_id for c in self.checks}
                }
            finally:
                if self._lease is not None:
                    self._lease.close()
        except Exception as e:  # a database hiccup must not end the whole measurement
            print(f"session check failed: {type(e).__name__}: {e}", file=sys.stderr)
        finally:
            self._session_at = self.clock()

    def _in_session(self, check: Check, now: datetime) -> bool:
        if self.clock() - self._session_at >= SESSION_EVERY:
            self._refresh_sessions(now)
        return self._sessions.get(check.jurisdiction_id, False)

    # --- one check --------------------------------------------------------------------------

    def _line(
        self,
        check: Check,
        url: str,
        resp: Response,
        now: datetime,
        state_key: tuple[str, int],
    ) -> dict[str, Any]:
        item_id: str | None = None
        item_time: datetime | None = None
        digests: set[str] | None = None
        new_items: list[tuple[str, str | None]] | None = None
        if check.kind == FEED_HEAD:
            item_id, item_time = _newest_item(resp.body)
        if check.items is not None and resp.status == 200:
            found = check.items(resp.body)
            digests = {digest for digest, _at in found}
            previous = self._previous.get(state_key)
            pool = found
            if previous is not None:
                # The change signal is an item digest that was not in the last response's set.
                known = previous.get("digests") or set()
                pool = [pair for pair in found if pair[0] not in known]
                new_items = pool
            item_id, item_time = _newest_change(pool)
        stamp = source_time(check, resp, item_time)
        is_head = check.method == "head"
        head_stamp = (resp.etag, resp.last_modified, resp.disposition) if is_head else None
        sha = hashlib.sha256(resp.body).hexdigest() if resp.status == 200 and not is_head else None
        previous = self._previous.get(state_key)
        changed = False
        if previous is not None and resp.status != 304:
            if is_head:
                # A HEAD carries no body, so its validators and export stamp are the change.
                changed = head_stamp != previous.get("stamp")
            elif (
                check.kind == FEED_HEAD and item_id is not None and previous.get("item") is not None
            ):
                changed = item_id != previous["item"]
            elif new_items is not None:
                changed = bool(new_items)
            elif sha is not None:
                changed = sha != previous.get("sha")
        state = dict(previous or {})
        if sha is not None:
            state["sha"] = sha
        if digests is not None:
            # Keep only the latest response's digests, so the state stays bounded.
            state["digests"] = digests
        if item_id is not None:
            state["item"] = item_id
        if head_stamp is not None and (resp.status != 304 or any(head_stamp)):
            state["stamp"] = head_stamp
        if resp.status == 304:
            # A 304 may leave out the validators; keep the last ones, or the next poll is
            # unconditional and downloads the whole body again.
            state["etag"] = resp.etag or state.get("etag")
            state["last_modified"] = resp.last_modified or state.get("last_modified")
            state["disposition"] = resp.disposition or state.get("disposition")
        else:
            state["etag"] = resp.etag
            state["last_modified"] = resp.last_modified
            state["disposition"] = resp.disposition
        self._previous[state_key] = state
        if stamp is None and resp.status == 304 and check.timestamp == "last_modified":
            # The 304 left out the header; the last one we saw is still the content's time.
            stamp = _http_date(state.get("last_modified"))
        return {
            "t": now.astimezone(UTC).isoformat(),
            "source": check.source,
            "url": url,
            "status": resp.status,
            "changed": changed,
            "bytes": len(resp.body),
            "etag": resp.etag,
            "last_modified": resp.last_modified,
            "source_time": _iso(stamp),
            "item": item_id,
        }

    def _pace(self, url: str) -> None:
        """Never send two requests to one host within a second, even if the fetcher does not
        pace (PoliteClient already does; this makes the property hold for any fetcher)."""
        host = self._host(url)
        last = self._last_host.get(host)
        if last is not None:
            wait = 1.0 - (self.clock() - last)
            if wait > 0:
                self.sleep(wait)
        self._last_host[host] = self.clock()

    def check(self, check: Check, now: datetime) -> list[dict[str, Any]]:
        if self.fetcher is None:
            raise RuntimeError("the probe has no fetcher")
        lines = []
        for index, (url, request_url) in enumerate(urls_for(check, now)):
            if self._backed_off(url):
                continue
            self._pace(url)
            state_key = (check.source, index)
            previous = self._previous.get(state_key)
            etag = last_modified = None
            if check.kind == CONDITIONAL and previous is not None:
                etag = previous.get("etag")
                last_modified = previous.get("last_modified")
            try:
                if check.method == "head":
                    resp = self.fetcher.head(request_url)
                else:
                    resp = self.fetcher.get(request_url, etag=etag, last_modified=last_modified)
            except Exception as e:  # a source that refused or vanished is one bad line
                resp = Response(request_url, 0, None, f"{type(e).__name__}: {e}".encode())
            if resp.status in (429, 503):
                self._failed(url)
            elif resp.status:
                self._ok(url)
            lines.append(self._line(check, url, resp, now, state_key))
        return lines

    def tick(self, now: datetime | None = None) -> list[dict[str, Any]]:
        now = now or self.now()
        lines = []
        for check in self._guarded():
            if not self._in_session(check, now):
                continue
            interval = max(self.every, check.min_every or 0)
            if self.clock() - self._last_run.get(check.source, float("-inf")) < interval:
                continue
            self._last_run[check.source] = self.clock()
            lines.extend(self.check(check, now))
        if lines:
            self.out.parent.mkdir(parents=True, exist_ok=True)
            with self.out.open("a", encoding="utf-8") as f:
                for line in lines:
                    f.write(json.dumps(line, separators=(",", ":")) + "\n")
        return lines

    def run(self, hours: float) -> None:
        stop_at = self.clock() + hours * 3600
        while self.clock() < stop_at:
            self.tick()
            self.sleep(min(self.every, max(0.0, stop_at - self.clock())))

    def close(self) -> None:
        if self._lease is not None:
            self._lease.close()
            self._lease = None


def _only(value: str | None) -> tuple[str, ...] | None:
    if not value:
        return None
    return tuple(part.strip() for part in value.split(",") if part.strip())


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.fast.lag_probe")
    parser.add_argument("--hours", type=float, required=True, help="how long to probe")
    parser.add_argument("--every", type=int, default=15, help="seconds between checks (>= 10)")
    parser.add_argument("--out", default=DEFAULT_OUT, help="JSONL output path")
    parser.add_argument("--only", default=None, help="comma-separated sources")
    args = parser.parse_args(argv)
    only = _only(args.only)
    checks = tuple(c for c in CHECKS if only is None or c.source in only)
    if only is not None:
        found = {c.source for c in checks}
        for name in only:
            if name not in found:
                print(f"{name}: no check (see fast.lag_checks)", file=sys.stderr)
    probe = Probe(
        fetcher=cast(Fetcher, PoliteClient(live_user_agent())),
        checks=checks,
        every=args.every,
        out=args.out,
    )
    try:
        probe.run(args.hours)
    finally:
        probe.close()
    if probe.skipped:
        print(f"{len(probe.skipped)} sources have no cheap check (kind none)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
