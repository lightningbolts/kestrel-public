"""Record Delaware fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.de_legis.record <out dir> <YYYYMMDD> [<YYYYMMDD> ...]

Reads, through `PoliteClient` (robots.txt, 1 request per second, the rule 13 User-Agent): the RSS
page and each stage feed it links to, the All Legislation page, the first page of the full list
for the current and the previous General Assembly, each day's Daily Record and its committee
lists, and every bill family those lists and list pages name. Each response is written gzipped
to `<out>/<name>.gz`, and `<out>/index.json` maps each method and URL to its file, so a test
replays exactly what the site answered. A second run reuses the files it finds and asks the site
only for what it lacks. Tests read these files and never call the site.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.de_legis import parse
from kestrel_ingest.adapters.de_legis.family import fetch_family
from kestrel_ingest.http import PoliteClient, Response, live_user_agent
from kestrel_ingest.pipeline.adapter import RawRef


class Recorder:
    """A client that keeps every answer."""

    def __init__(self, client: Any, out: Path) -> None:
        self.client = client
        self.out = out
        index = out / "index.json"
        self.index: dict[str, dict[str, Any]] = (
            json.loads(index.read_text()) if index.exists() else {}
        )

    def _held(self, method: str, url: str) -> Response | None:
        """A response recorded by an earlier run, so a second run asks the site only for what
        it lacks."""
        held = self.index.get(f"{method} {url}")
        if held is None:
            return None
        body = gzip.decompress((self.out / held["file"]).read_bytes())
        return Response(url, held["status"], held["media_type"], body)

    def _keep(self, method: str, resp: Response) -> Response:
        slug = re.sub(r"[^A-Za-z0-9]+", "-", resp.url.split("://", 1)[1])[:90].strip("-")
        name = f"{slug}-{hashlib.sha256(resp.url.encode()).hexdigest()[:8]}"
        (self.out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))
        self.index[f"{method} {resp.url}"] = {
            "file": f"{name}.gz",
            "status": resp.status,
            "media_type": resp.media_type,
        }
        print(f"{method} {resp.url}: HTTP {resp.status}, {len(resp.body)} bytes")
        return resp

    def get(self, url: str, **kw: Any) -> Response:
        return self._held("GET", url) or self._keep("GET", self.client.get(url, **kw))

    def post(self, url: str, body: bytes, content_type: str) -> Response:
        held = self._held("POST", url)
        return held or self._keep("POST", self.client.post(url, body, content_type))


def record(client: Any, out: Path, days: list[date]) -> None:
    rec = Recorder(client, out)
    page = rec.get(parse.RSS_PAGE)
    for url in parse.feed_links(page.body):
        rec.get(url)
    ga = parse.current_ga(rec.get(parse.ALL_PAGE).body)
    starts: list[int] = []
    for g in (ga, ga - 1):
        listed = rec.post(parse.all_legislation_url(g, 1), parse.KENDO_FORM, parse.FORM_TYPE)
        starts += [b.legislation_id for b in parse.all_legislation(listed.body)[1]]
    for day in days:
        daily = parse.daily_record(rec.get(parse.daily_url(day)).body)
        changes = list(daily.changes)
        for kind, ids in (("report", daily.reports), ("assignment", daily.assignments)):
            for cid in ids:
                body = rec.post(
                    parse.committee_url(kind, cid, day), parse.KENDO_FORM, parse.FORM_TYPE
                )
                changes += parse.committee_changes(kind, cid, body.body)
        starts += [c.legislation_id for c in changes]
    covered: set[int] = set()
    for lid in dict.fromkeys(starts):
        if lid in covered:
            continue
        raw = fetch_family(rec, RawRef(parse.SOURCE, str(lid), {"id": lid}))
        covered |= {int(p.name.split("/", 1)[1]) for p in raw.parts if p.name.startswith("page/")}
    (out / "index.json").write_text(json.dumps(rec.index, indent=1, sort_keys=True) + "\n")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    days = [date(int(d[:4]), int(d[4:6]), int(d[6:8])) for d in argv[1:]]
    record(PoliteClient(live_user_agent()), out, days)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
