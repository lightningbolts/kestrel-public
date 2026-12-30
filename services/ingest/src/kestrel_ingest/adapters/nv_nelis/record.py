"""Record NELIS fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.nv_nelis.record <out dir> <slug> <bill> [<bill> ...]

for example `... tests/fixtures/nv_nelis 83rd2025 AB1 SB10`. It reads the session's bill tree
(both chambers), then every part the runner reads for each named bill, and writes each body
gzipped into `<out>/<slug>/`, with `manifest.json` mapping each URL to its file. Tests answer
the same URLs from these files and never call NELIS.

Requests go through PoliteClient: robots.txt, 1 request per second, and the rule 13
User-Agent.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

from kestrel_ingest.adapters.nv_nelis import endpoints
from kestrel_ingest.adapters.nv_nelis.fetch import detail_parts, overview_part
from kestrel_ingest.adapters.nv_nelis.parse import parse_tree
from kestrel_ingest.fast.live import get_part
from kestrel_ingest.http import PoliteClient, live_user_agent
from kestrel_ingest.pipeline.adapter import RawPart


def _save(root: Path, manifest: dict[str, dict[str, str]], part: RawPart) -> None:
    name = f"{part.name}-{hashlib.sha256(part.url.encode()).hexdigest()[:10]}.html.gz"
    if part.name.startswith("tree"):
        name = f"{part.name}.json.gz"
    (root / name).write_bytes(gzip.compress(part.body, mtime=0))
    manifest[part.url] = {"file": name, "media_type": part.media_type or ""}
    print(f"{part.url}: {len(part.body)} bytes -> {name}")


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    slug, wanted = argv[1], argv[2:]
    root = Path(argv[0]) / slug
    root.mkdir(parents=True, exist_ok=True)
    path = root / "manifest.json"
    manifest = json.loads(path.read_text()) if path.exists() else {}
    client = PoliteClient(live_user_agent())
    keys: dict[str, int] = {}
    for chamber, node in endpoints.TREE_NODES.items():
        part = get_part(client, f"tree-{chamber}", endpoints.tree(slug, node))
        _save(root, manifest, part)
        keys.update({b.identifier.replace(" ", ""): b.key for b in parse_tree(part.body)})
    for bill in wanted:
        key = keys[bill]
        for part in [overview_part(client, slug, key), *detail_parts(client, slug, key)]:
            _save(root, manifest, part)
    path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
