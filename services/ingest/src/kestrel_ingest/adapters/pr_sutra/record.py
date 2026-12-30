"""Record SUTRA fixtures once (AGENTS.md rule 14). Tests never call the site.

    python -m kestrel_ingest.adapters.pr_sutra.record <out> list <YYYY-MM-DD> <YYYY-MM-DD>
    python -m kestrel_ingest.adapters.pr_sutra.record <out> measure <id> [<id> ...]

`list` saves every page of the event-date list for the range as
`lists/<since>_<until>-p<N>.html.gz`, following the "Página Siguiente" link. `measure` saves each
measure page as `measures/<id>.html.gz` (a missing id is saved too: SUTRA answers it with HTTP
200 and "Medida no encontrada"). Files are gzipped because a 50-measure list page is about
1.4 MB. `manifest.json` records each file's URL, fetch time, HTTP status, media type and the
SHA-256 of the body as received. A file already in the manifest is never fetched again.

It uses the fixture-recording User-Agent, 1 request per second per host, and obeys robots.txt
(`PoliteClient`), which disallows only `/SutraFiles*`, `/admin` and `/login`.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from kestrel_ingest.adapters.pr_sutra import endpoints
from kestrel_ingest.adapters.pr_sutra.parse import parse_list
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient


class Recorder:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
        path = out / "manifest.json"
        self.manifest: dict[str, dict[str, object]] = (
            json.loads(path.read_text()) if path.exists() else {}
        )

    def save(self, rel: str, url: str) -> bytes:
        path = self.out / rel
        if rel in self.manifest and path.exists():
            return gzip.decompress(path.read_bytes())
        resp = self.client.get(url)
        if resp.status != 200:
            raise RuntimeError(f"{url}: HTTP {resp.status}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(resp.body, mtime=0))
        self.manifest[rel] = {
            "url": url,
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "http_status": resp.status,
            "media_type": resp.media_type,
            "sha256": hashlib.sha256(resp.body).hexdigest(),
        }
        text = json.dumps(dict(sorted(self.manifest.items())), indent=1) + "\n"
        (self.out / "manifest.json").write_text(text)
        print(f"{rel} ({len(resp.body)} bytes)", flush=True)
        return resp.body

    def record_list(self, since: date, until: date) -> None:
        page = 1
        while True:
            body = self.save(
                f"lists/{since}_{until}-p{page}.html.gz", endpoints.event_list(since, until, page)
            )
            listed = parse_list(body)
            if listed.next_page is None:
                return
            page = listed.next_page

    def record_measure(self, sutra_id: int) -> None:
        self.save(f"measures/{sutra_id}.html.gz", endpoints.measure(sutra_id))


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] not in ("list", "measure"):
        print(__doc__, file=sys.stderr)
        return 2
    recorder = Recorder(Path(argv[0]))
    if argv[1] == "list":
        recorder.record_list(date.fromisoformat(argv[2]), date.fromisoformat(argv[3]))
    else:
        for raw in argv[2:]:
            recorder.record_measure(int(raw))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
