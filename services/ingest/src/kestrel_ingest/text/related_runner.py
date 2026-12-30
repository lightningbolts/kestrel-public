"""The related-bills rebuild runner (K-894, decision 0797).

    python -m kestrel_ingest.text.related_runner --limit 3000

runs `text.worker --related-only` (K-893, decision 0796) under its own module name. The worker
server's `slot.sh` picks a job's lane from its module: `kestrel_ingest.text.worker` is in the
catch-up lane, whose two slots the main text worker and the dashboards job hold for hours, so the
rebuild runner waited its full 50 minutes and skipped every start. A related_bills job holds a
connection for about a second and commits each job, so it does not need the catch-up lane's
protection from long transactions; under this module name it takes a live-lane slot.
"""

from __future__ import annotations

import sys

from kestrel_ingest.text import worker


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    return worker.main(["--related-only", *args])


if __name__ == "__main__":
    sys.exit(main())
