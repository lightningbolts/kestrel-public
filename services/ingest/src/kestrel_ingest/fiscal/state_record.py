"""Record the K-224 fiscal note fixtures once from each source (AGENTS.md rule 14).

    python -m kestrel_ingest.fiscal.state_record services/ingest/tests/fixtures/state_fiscal

Writes each fetched payload, gzipped, and `manifest.json`, which maps each file to the URL it
came from, so the tests replay the runner with the real requests and never call a source.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

from kestrel_ingest.fiscal.states_live import TX_HOST, me_note_links, me_url, ut_url, wy_url
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, FtpClient, PoliteClient

TX_SESSION = "89R"
TX_GROUP = f"/bills/{TX_SESSION}/fiscalNotes/HTML/house_bills/HB00001_HB00099"
TX_FILES = 3  # the first files of the group: HB 2's notes and its neighbors'
UT = (("2025", "HB", 30), ("2026", "HB", 1), ("2025", "HB", 9999))  # the last has no note
WY = (("2025", "HB", n) for n in (2, 3, 4, 6, 18))  # cost, indeterminate, revenue, none, cost
ME = (("132", 1449), ("132", 132))


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, dict[str, object]] = {}

    def save(name: str, url: str, status: int, body: bytes) -> None:
        (out / name).write_bytes(gzip.compress(body, mtime=0))
        manifest[name] = {"url": url, "status": status}
        print(f"{name}: HTTP {status}, {len(body)} bytes")

    ftp = FtpClient(FIXTURE_RECORDING_USER_AGENT).open(TX_HOST)
    try:
        files = sorted(ftp.list(f"ftp://{TX_HOST}{TX_GROUP}"))
        save("tx-listing.txt.gz", f"ftp://{TX_HOST}{TX_GROUP}", 200, "\n".join(files).encode())
        picked = [f for f in files if "/HB00002" in f] + [f for f in files if "/HB00002" not in f]
        for path in picked[:TX_FILES]:
            resp = ftp.get(f"ftp://{TX_HOST}{path}", mdtm=False)
            save(f"tx-{path.rsplit('/', 1)[1].lower()}.gz", resp.url, resp.status, resp.body)
    finally:
        ftp.close()

    web = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    for session, kind, number in UT:
        url = ut_url(session, kind, number)
        resp = web.get(url)
        save(f"ut-{session}-{kind}{number}.html.gz", url, resp.status, resp.body)
    for session, kind, number in WY:
        url = wy_url(session, kind, number)
        resp = web.get(url)
        save(f"wy-{session}-{kind}{number}.json.gz", url, resp.status, resp.body)
    for session, number in ME:
        url = me_url(session, number)
        resp = web.get(url)
        save(f"me-{session}-ld{number}.html.gz", url, resp.status, resp.body)
        for note_id, note_url in me_note_links(resp.body, url):
            note = web.get(note_url)
            save(f"me-{session}-{note_id.lower()}.htm.gz", note_url, note.status, note.body)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
