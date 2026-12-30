"""Link stored sponsors to members, in place (decision 0102).

    python -m kestrel_ingest.pipeline.sponsors wa [ca il ...]

For each state, deletes the copies of a sponsor stored twice on one bill and links the rows
with no person by a name only one member of the bill's session has (`commit.link_sponsors`).
It writes no events and leaves `changed_at` alone. New writes are linked by the committer as
they arrive; this is for rows stored before decision 0102.

Connects with KESTREL_NORMALIZER_DATABASE_URL, the one writer of core (AGENTS.md rule 2). Each
state commits on its own. Production runs it from the worker, never from a laptop.
"""

from __future__ import annotations

import os
import sys

from kestrel_ingest.db import connect
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.commit import link_sponsors


def main(argv: list[str] | None = None) -> int:
    states = [s.lower() for s in (sys.argv[1:] if argv is None else argv)]
    unknown = [s for s in states if s not in JURISDICTIONS]
    if not states or unknown:
        print(f"usage: sponsors <state> ...; unknown: {unknown}", file=sys.stderr)
        return 2
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    conn = connect(url)
    try:
        for state in states:
            counts = link_sponsors(conn.cursor(), JURISDICTIONS[state].id)
            conn.commit()
            print(state, counts)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
