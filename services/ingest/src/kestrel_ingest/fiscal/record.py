"""Record the fiscal note test fixtures once from OFM (AGENTS.md rule 14).

    python -m kestrel_ingest.fiscal.record services/ingest/tests/fixtures/wa_ofm_fiscal

Writes the 2025-26 package list and a few package PDFs, gzipped to stay well under 1 MB each,
and `manifest.json`, which maps each file to the URL (and, for the list, the POST body) it came
from, so the tests replay the runner with the real requests and never call the source.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.fiscal.listing import FORM_TYPE, SEARCH_URL, pdf_url, search_body
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient

BIENNIUM = "2025-26"
# HB 1001 (state agencies), HB 2689 Partial and a proposed substitute's note with negative
# amounts, SB 5222 (the courts' judicial note with county and city tables, and a local
# government note), and SB 5682 (with a Department of Revenue note).
PACKAGES = (71639, 76669, 77398, 73811, 73576)


def main(out: Path) -> None:
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    manifest: dict[str, dict[str, str]] = {}
    out.mkdir(parents=True, exist_ok=True)

    def save(name: str, url: str, body: bytes | None = None) -> None:
        resp = client.post(url, body, FORM_TYPE) if body is not None else client.get(url)
        if resp.status != 200:
            raise RuntimeError(f"{url}: HTTP {resp.status}")
        (out / name).write_bytes(gzip.compress(resp.body, mtime=0))
        manifest[name] = {"url": url, **({"body": body.decode()} if body is not None else {})}
        print(f"{name}: {len(resp.body)} bytes")

    save(f"list-{BIENNIUM}.json.gz", SEARCH_URL, search_body(BIENNIUM))
    for package_id in PACKAGES:
        save(f"package-{package_id}.pdf.gz", pdf_url(package_id))
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
