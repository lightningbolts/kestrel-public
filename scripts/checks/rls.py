"""Fail when an app table has no row-level security policy (AGENTS.md rule 15).

Reads the catalog of a migrated database. Every ordinary or partitioned table in the app schema
must have row-level security enabled and at least one policy. The only exceptions are tables
that hold no workspace data, listed in EXEMPT with the reason from schema.sql section 16.
Adding a table to EXEMPT needs the owner's approval in the pull request.

Connects with --url, else the local Docker database named by KESTREL_DB_NAME (default kestrel).
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlparse

import pg8000.dbapi

EXEMPT = {
    "email_suppressions": "no workspace data; the web role may only insert",
    "stripe_events": "no workspace data; the web role has no grant",
}

QUERY = """
select c.relname, c.relrowsecurity, count(p.oid)
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
left join pg_policy p on p.polrelid = c.oid
where n.nspname = 'app' and c.relkind in ('r', 'p') and not c.relispartition
group by c.relname, c.relrowsecurity
order by c.relname
"""

DEFAULT_URL = (
    f"postgres://kestrel:kestrel@localhost:5432/{os.environ.get('KESTREL_DB_NAME', 'kestrel')}"
)


@dataclass(frozen=True)
class Violation:
    table: str
    reason: str


def find_violations(cursor: Any) -> list[Violation]:
    cursor.execute(QUERY)
    found = []
    for table, rls_on, policies in cursor.fetchall():
        if table in EXEMPT:
            continue
        if not rls_on:
            found.append(Violation(table, "row-level security is not enabled"))
        elif policies == 0:
            found.append(Violation(table, "row-level security is on but the table has no policy"))
    return found


def connect(url: str) -> Any:
    parts = urlparse(url)
    return pg8000.dbapi.connect(
        host=parts.hostname or "localhost",
        port=parts.port or 5432,
        database=parts.path.lstrip("/"),
        user=unquote(parts.username or ""),
        password=unquote(parts.password or ""),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=DEFAULT_URL)
    args = parser.parse_args(argv)

    conn = connect(args.url)
    try:
        found = find_violations(conn.cursor())
    finally:
        conn.close()
    for v in found:
        print(f"FAIL app.{v.table}: {v.reason}")
    if found:
        return 1
    print("row-level security check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
