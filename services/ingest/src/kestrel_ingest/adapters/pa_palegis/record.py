"""Record the Pennsylvania fixtures once from palegis.us (AGENTS.md rule 14, decision 0225).

    python -m kestrel_ingest.adapters.pa_palegis.record <out dir>

Fetches robots.txt, the 2025-2026 Bill History zip (HEAD and GET), the House and Senate votes
feeds, and the House Daily Session Update feed, then the roll call pages and reports the
fixtures need, through PoliteClient (robots.txt, the rule 13 User-Agent, 1 request a second).

The full zip (1.7 MB) and feeds are larger than the repo's 1 MB file limit and name thousands
of bills, so the recorder keeps only the fixture bills (`BILLS`), cutting the files at their own
element boundaries: each kept `<bill>` and `<item>` is the source's bytes, unchanged. Only the
history root's `totalDocuments` is set to the number of bills kept. Pages are gzipped. Tests read
these files and never call palegis.us.
"""

from __future__ import annotations

import gzip
import io
import json
import re
import sys
import zipfile
from pathlib import Path

from kestrel_ingest.adapters.pa_palegis.parse import (
    HOST,
    REPORTS_RSS,
    VOTES_RSS,
    history_url,
    report_day,
    rss_items,
    vote_items,
)
from kestrel_ingest.http import PoliteClient, live_user_agent

CODE = "2025_0"
# The fixture bills: floor results of Oct. 21, 2026 (HB 69 concurrence, HB 1827 final passage,
# HR 138 adopted), a bill that reached the Governor in November (SB 481), a Senate roll call on
# Nov. 17 (SB 1273), resolutions offered in November (HR 654, HR 659), and a quiet bill (HB 17).
BILLS = ("HB 17", "HB 69", "HB 1827", "HR 138", "HR 654", "HR 659", "SB 481", "SB 1273")
# The reports read live in the tests: those posted on or after the cutoff day (tests/pa_palegis).
REPORT_DAYS = ("20261021", "20261110", "20261119")
OLDER_REPORTS = 3  # reports before them kept in the feed, noted by the backfill unread


def _bill_id(identifier: str) -> str:
    kind, number = identifier.split()
    return f"20250{kind}{int(number):04d}"


def _keep_bills(xml: bytes, keep: set[str]) -> bytes:
    blocks = list(re.finditer(rb'\t*<bill id="([^"]+)".*?</bill>\r?\n', xml, re.S))
    kept = [m for m in blocks if m[1].decode() in keep]
    if len(kept) != len(keep):
        raise SystemExit(f"found {len(kept)} of {len(keep)} fixture bills")
    head = xml[: blocks[0].start()]
    tail = xml[blocks[-1].end() :]
    head = re.sub(rb'totalDocuments="\d+"', f'totalDocuments="{len(kept)}"'.encode(), head, count=1)
    return head + b"".join(m[0] for m in kept) + tail


def _keep_items(xml: bytes, keep: list[bool]) -> bytes:
    blocks = list(re.finditer(rb"[ \t]*<item>.*?</item>\r?\n", xml, re.S))
    if len(blocks) != len(keep):
        raise SystemExit("the feed's items do not match its parse")
    head, tail = xml[: blocks[0].start()], xml[blocks[-1].end() :]
    return head + b"".join(m[0] for m, k in zip(blocks, keep, strict=True) if k) + tail


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0])
    (out / "roll-calls").mkdir(parents=True, exist_ok=True)
    (out / "reports").mkdir(exist_ok=True)
    client = PoliteClient(live_user_agent())
    meta: dict[str, object] = {}

    robots = client.get(f"{HOST}/robots.txt")
    (out / "robots.txt").write_bytes(robots.body)

    url = history_url(CODE)
    head = client.head(url)
    resp = client.get(url)
    print(f"history: HEAD {head.status} {head.disposition}; GET {resp.status}, {len(resp.body)} B")
    with zipfile.ZipFile(io.BytesIO(resp.body)) as z:
        (name,) = z.namelist()
        info = z.getinfo(name)
        xml = z.read(name)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            zipfile.ZipInfo(name, info.date_time), _keep_bills(xml, {_bill_id(b) for b in BILLS})
        )
    (out / "history.zip").write_bytes(buf.getvalue())
    meta["history"] = {
        "disposition": resp.disposition,
        "head_disposition": head.disposition,
        "media_type": resp.media_type,
        "etag": resp.etag,
        "last_modified": resp.last_modified,
        "bytes": len(resp.body),
    }

    wanted = {tuple(b.split()) for b in BILLS}
    for chamber, feed_url in sorted(VOTES_RSS.items()):
        feed = client.get(feed_url)
        items = vote_items(feed.body, chamber)
        days = {
            i.published.date()
            for i in items
            if (i.bill_type, str(i.base_number)) in wanted and i.published
        }
        keep = [
            (i.bill_type, str(i.base_number)) in wanted
            or (i.bill_type is None and i.published is not None and i.published.date() in days)
            for i in items
        ]
        (out / f"votes-{chamber.lower()}.xml").write_bytes(_keep_items(feed.body, keep))
        meta[f"votes-{chamber.lower()}"] = {"media_type": feed.media_type, "etag": feed.etag}
        for item, k in zip(items, keep, strict=True):
            if not k or item.bill_type is None:
                continue
            page = client.get(item.url)
            print(f"roll call {item.key}: HTTP {page.status}, {len(page.body)} B")
            path = out / "roll-calls" / f"{chamber}-{item.number}.html.gz"
            path.write_bytes(gzip.compress(page.body, mtime=0))

    feed = client.get(REPORTS_RSS)
    posts = rss_items(feed.body)
    report_days = [report_day(p) for p in posts]
    stamps = [d.strftime("%Y%m%d") if d else "" for d in report_days]
    recent = [s in REPORT_DAYS for s in stamps]
    first_recent = max(i for i, r in enumerate(recent) if r)
    keep = [r or first_recent < i <= first_recent + OLDER_REPORTS for i, r in enumerate(recent)]
    (out / "reports.xml").write_bytes(_keep_items(feed.body, keep))
    meta["reports"] = {"media_type": feed.media_type, "etag": feed.etag}
    for post, stamp in zip(posts, stamps, strict=True):
        if stamp in REPORT_DAYS:
            page = client.get(post.link)
            print(f"report {stamp}: HTTP {page.status}, {len(page.body)} B, {page.media_type}")
            (out / "reports" / f"{stamp}.html.gz").write_bytes(gzip.compress(page.body, mtime=0))

    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
