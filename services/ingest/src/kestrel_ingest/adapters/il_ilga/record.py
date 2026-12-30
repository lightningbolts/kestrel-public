"""Record Illinois General Assembly fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.il_ilga.record <out dir> <Weekday>... [<bill code>...]

Fetches, through `PoliteClient` (robots.txt, the 10 second Crawl-delay, the rule 13 User-Agent):

* `/Legislation`, for the General Assembly's GaId and SessionId;
* the Status of Bills report of each weekday named;
* the status page and the BillStatus XML file of every bill those reports list (at most
  `KESTREL_IL_RECORD_MAX`, default 40), and of each bill code named ('HB1016');
* the BillStatus XML directory listing, and the text directory listing of each bill type the
  reports name.

Each body is written gzipped to `<out>/<name>.gz`, and `<out>/manifest.json` records each URL
with its status, ETag, Last-Modified and fetch time. A second, conditional GET of the first
report checks that the host answers 304 to its own validators. Tests read these files and never
call ilga.gov.
"""

from __future__ import annotations

import gzip
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from kestrel_ingest.adapters.il_ilga import parse
from kestrel_ingest.http import PoliteClient, Response, live_user_agent


def _save(out: Path, manifest: dict[str, dict[str, object]], name: str, resp: Response) -> None:
    print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}")
    manifest[name] = {
        "url": resp.url,
        "status": resp.status,
        "media_type": resp.media_type,
        "etag": resp.etag,
        "last_modified": resp.last_modified,
        "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    if resp.status == 200:
        (out / f"{name}.gz").write_bytes(gzip.compress(resp.body, mtime=0))


def main(argv: list[str]) -> int:
    weekdays = [a for a in argv[1:] if a in parse.WEEKDAYS]
    try:
        named = [parse.bill_ref(a) for a in argv[1:] if a not in parse.WEEKDAYS]
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    if len(argv) < 2 or not weekdays:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    limit = int(os.environ.get("KESTREL_IL_RECORD_MAX", "40"))
    client = PoliteClient(live_user_agent())
    manifest: dict[str, dict[str, object]] = {}

    resp = client.get(parse.legislation_url())
    _save(out, manifest, "legislation.html", resp)
    ga = parse.assembly(resp.body)
    print(f"General Assembly {ga.number}: GaId {ga.ga_id}, SessionId {ga.session_id}")

    bills: list[parse.BillRef] = []
    first: tuple[str, Response] | None = None
    for weekday in weekdays:
        resp = client.get(parse.report_url(weekday))
        _save(out, manifest, f"report-{weekday}.pdf", resp)
        if resp.status != 200:
            continue
        first = first or (weekday, resp)
        for row in parse.report(resp.body).rows:
            if row.bill not in bills:
                bills.append(row.bill)

    bills = bills[:limit] + [b for b in named if b not in bills[:limit]]
    for bill in bills:
        _save(out, manifest, f"status-{bill.code}.html", client.get(parse.status_url(ga, bill)))
        url = parse.xml_dir_url(ga) + parse.xml_name(ga, bill)
        _save(out, manifest, f"xml-{bill.code}.xml", client.get(url))

    _save(out, manifest, "xml-listing.html", client.get(parse.xml_dir_url(ga)))
    for bill_type in sorted({b.bill_type for b in bills}):
        resp = client.get(parse.text_dir_url(ga, bill_type))
        _save(out, manifest, f"text-listing-{bill_type}.html", resp)

    if first is not None:
        weekday, resp = first
        again = client.get(
            parse.report_url(weekday), etag=resp.etag, last_modified=resp.last_modified
        )
        print(
            f"conditional GET of report-{weekday}.pdf: HTTP {again.status}, {len(again.body)} bytes"
        )
        manifest[f"report-{weekday}.pdf"]["conditional_status"] = again.status

    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
