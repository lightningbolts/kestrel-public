"""Record the Maryland fixtures once (AGENTS.md rule 14). Tests never call the source.

    uv run python -m kestrel_ingest.adapters.md_mgaleg.record tests/fixtures/md_mgaleg

Saves, through `PoliteClient` (robots.txt, 1 request per second, the Kestrel User-Agent):

* `2026RS/legislation.json.xz`: the whole 2026 master list (8 MB raw, xz to stay under the 1 MB
  file limit) and `2027RS/legislation.json`, the 2027 list as it stood before prefiling.
* `2026RS/<bill>/details.html.gz`: each sample bill's page with its full history.
* `2026RS/votes/...` and `2026RS/votes_comm/...`: every roll call PDF those pages link (xz:
  their embedded fonts barely gzip).
* `floor/check-<chamber>.json`: the floor page's change check, out of session.

`manifest.json` records each file's URL, fetch time, HTTP status, media type, and the SHA-256 of
the body as received. The floor proceedings return HTTP 500 out of session, so their format is
recorded in January (TASKS.md K-118).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import lzma
import sys
from datetime import UTC, datetime
from pathlib import Path

from kestrel_ingest.adapters.md_mgaleg import endpoints
from kestrel_ingest.adapters.md_mgaleg.history import parse_history, vote_links
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient

CODE = "2026RS"

# The sample: a mix of outcomes and measure types from the 2026 session.
SAMPLE = {
    "HB0001": "passed the House, in Senate committee; floor amendments with roll calls",
    "SB0002": "HB 1's crossfile, heard in the Senate",
    "HB0007": "approved by the Governor, chapter 30",
    "HB0014": "conference committee",
    "HB0107": "enacted without the Governor's signature (Article II, section 17(c))",
    "HB0862": "veto overridden",
    "HB0344": "unfavorable committee report",
    "HB0039": "withdrawn by the sponsor",
    "HB0390": "first reading only",
    "SB0001": "Senate bill, approved by the Governor",
    "HJ0005": "joint resolution, enacted",
    "HS0002": "House simple resolution, first reading",
    "SJ0005": "Senate joint resolution, first reading",
}


class Recorder:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
        path = out / "manifest.json"
        self.manifest: dict[str, dict[str, object]] = (
            json.loads(path.read_text()) if path.exists() else {}
        )

    def save(self, rel: str, url: str, *, post: bytes | None = None) -> bytes:
        path = self.out / rel
        if rel in self.manifest and path.exists():  # recorded already: never fetch twice
            return _unpack(rel, path.read_bytes())
        if post is None:
            resp = self.client.get(url)
        else:
            resp = self.client.post(url, post, "application/json;charset=utf-8")
        if resp.status != 200:
            raise RuntimeError(f"{url}: HTTP {resp.status}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_pack(rel, resp.body))
        self.manifest[rel] = {
            "url": url,
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "http_status": resp.status,
            "media_type": resp.media_type,
            "sha256": hashlib.sha256(resp.body).hexdigest(),
            **({"etag": resp.etag} if resp.etag else {}),
            **({"last_modified": resp.last_modified} if resp.last_modified else {}),
            **({"post": post.decode()} if post is not None else {}),
        }
        text = json.dumps(dict(sorted(self.manifest.items())), indent=1) + "\n"
        (self.out / "manifest.json").write_text(text)
        print(f"{rel} ({len(resp.body)} bytes)", flush=True)
        return resp.body

    def record(self) -> None:
        self.save(f"{CODE}/legislation.json.xz", endpoints.legislation_json(CODE))
        self.save("2027RS/legislation.json", endpoints.legislation_json("2027RS"))
        for chamber in endpoints.CHAMBERS:
            self.save(
                f"floor/check-{chamber}.json",
                endpoints.check_proceedings(),
                post=endpoints.check_body(chamber),
            )
        for bill in SAMPLE:
            page = self.save(f"{CODE}/{bill}/details.html.gz", endpoints.details(bill, CODE))
            for href in vote_links(parse_history(page)):
                self.save(href.lstrip("/") + ".xz", endpoints.absolute(href))


def _pack(rel: str, body: bytes) -> bytes:
    if rel.endswith(".xz"):
        return lzma.compress(body, preset=9 | lzma.PRESET_EXTREME)
    if rel.endswith(".gz"):
        return gzip.compress(body, mtime=0)
    return body


def _unpack(rel: str, data: bytes) -> bytes:
    if rel.endswith(".xz"):
        return lzma.decompress(data)
    if rel.endswith(".gz"):
        return gzip.decompress(data)
    return data


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    Recorder(Path(sys.argv[1])).record()
    return 0


if __name__ == "__main__":
    sys.exit(main())
