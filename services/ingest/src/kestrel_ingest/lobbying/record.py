"""Record the PDC lobbying test fixtures once from data.wa.gov (AGENTS.md rule 14).

    python -m kestrel_ingest.lobbying.record services/ingest/tests/fixtures/wa_pdc

Writes, gzipped, every page a first load from FLOOR in pages of PAGE_SIZE asks for (the
runner's own URLs), one page of L-2 reports in each report_data format (2.0, 1.0, 0.9) for the
parser tests, the registrations the recorded reports name, and
`manifest.json`, which maps each file to its URL, so the tests replay the runner with the real
requests and never call the source.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path
from urllib.parse import urlencode

from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient
from kestrel_ingest.lobbying import pdc

FLOOR = "2026-11-21T00:00:00"
PAGE_SIZE = 50


def _sample(where: str, limit: int) -> str:
    query = {"$select": "*,:id,:updated_at", "$where": where, "$order": ":id", "$limit": str(limit)}
    return f"{pdc.HOST}/resource/{pdc.REPORTS}.json?" + urlencode(query)


# One page of L-2 reports in each report_data format, for the parser tests.
SAMPLES = {
    "session-sample.json.gz": _sample("origin = 'L2' and report_from = '2025-02-01T00:00:00'", 40),
    "format-1.0-sample.json.gz": _sample(
        "origin = 'L2' and version = '1.0' and report_from = '2024-02-01T00:00:00'", 40
    ),
    "format-0.9-sample.json.gz": _sample(
        "origin = 'L2' and version = '0.9' and report_from = '2019-02-01T00:00:00'", 20
    ),
}


def main(out: Path, *, samples_only: bool = False) -> None:
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    path = out / "manifest.json"
    manifest: dict[str, dict[str, str]] = json.loads(path.read_text()) if samples_only else {}
    out.mkdir(parents=True, exist_ok=True)

    def save(name: str, url: str) -> int:
        resp = client.get(url)
        if resp.status != 200:
            raise RuntimeError(f"{url}: HTTP {resp.status}")
        (out / name).write_bytes(gzip.compress(resp.body, mtime=0))
        manifest[name] = {"url": url}
        rows = len(pdc.decode(resp.body))
        print(f"{name}: {len(resp.body)} bytes, {rows} rows")
        return rows

    for dataset in () if samples_only else pdc.DATASETS:
        offset = 0
        while (
            save(f"{dataset}-{offset}.json.gz", pdc.page_url(dataset, FLOOR, offset, PAGE_SIZE))
            == PAGE_SIZE
        ):
            offset += PAGE_SIZE
    for name, url in SAMPLES.items():
        if not samples_only or name not in manifest:
            save(name, url)
    # The registrations the recorded reports name, which a first load from FLOOR mostly does not
    # read (they were filed earlier): the tests load them first, as earlier runs would have.
    named = sorted(
        {
            str(s.registration_id)
            for dataset_page in sorted(n for n in manifest if n.startswith(pdc.REPORTS))
            for row in pdc.decode(gzip.decompress((out / dataset_page).read_bytes()))
            for parsed in [pdc.parse_report(row)]
            if parsed
            for s in parsed.sources
            if s.registration_id is not None
        },
        key=int,
    )
    ids = ", ".join(f"'{i}'" for i in named)
    query = {"$select": "*,:id,:updated_at", "$where": f"report_number in ({ids})", "$order": ":id",
             "$limit": "5000"}  # fmt: skip
    save(
        "named-registrations.json.gz",
        f"{pdc.HOST}/resource/{pdc.EMPLOYMENTS}.json?" + urlencode(query),
    )
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]), samples_only="--samples" in sys.argv[2:])
