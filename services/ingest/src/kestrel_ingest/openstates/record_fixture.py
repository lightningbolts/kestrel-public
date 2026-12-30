"""Record real Open States rows from the restored dump as a test fixture (AGENTS.md rule 14).

    python -m kestrel_ingest.openstates.record_fixture --state wa --session 2025-2026 \\
        --limit 25 > services/ingest/tests/fixtures/openstates/wa_2025_2026.json

Reads OS_DATABASE_URL (default STAGING_DATABASE_URL). Takes the first `limit` bills of one
Open States session, with their actions, votes, vote counts, person votes, versions, and
sponsorships, plus the state's jurisdiction, sessions, and organizations, in the format the
tests load (json_populate_recordset per table). Person votes and sponsorships carry
legislators' names, which are public record; nothing from testimony is read (rule 11).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from kestrel_ingest.db import connect
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS

_QUERIES = {
    "opencivicdata_jurisdiction": "select t.* from os.opencivicdata_jurisdiction t where t.id = %s",
    "opencivicdata_legislativesession": (
        "select t.* from os.opencivicdata_legislativesession t where t.jurisdiction_id = %s"
    ),
    "opencivicdata_organization": (
        "select t.* from os.opencivicdata_organization t where t.jurisdiction_id = %s"
    ),
    "opencivicdata_bill": "select t.* from os.opencivicdata_bill t where t.id = any(%s)",
    "opencivicdata_billaction": (
        "select t.* from os.opencivicdata_billaction t where t.bill_id = any(%s)"
    ),
    "opencivicdata_billactionrelatedentity": (
        "select t.* from os.opencivicdata_billactionrelatedentity t"
        " join os.opencivicdata_billaction a on a.id = t.action_id where a.bill_id = any(%s)"
    ),
    "opencivicdata_voteevent": (
        "select t.* from os.opencivicdata_voteevent t where t.bill_id = any(%s)"
    ),
    "opencivicdata_votecount": (
        "select t.* from os.opencivicdata_votecount t join os.opencivicdata_voteevent v"
        " on v.id = t.vote_event_id where v.bill_id = any(%s)"
    ),
    "opencivicdata_personvote": (
        "select t.* from os.opencivicdata_personvote t join os.opencivicdata_voteevent v"
        " on v.id = t.vote_event_id where v.bill_id = any(%s)"
    ),
    "opencivicdata_billversion": (
        "select t.* from os.opencivicdata_billversion t where t.bill_id = any(%s)"
    ),
    "opencivicdata_billversionlink": (
        "select t.* from os.opencivicdata_billversionlink t join os.opencivicdata_billversion v"
        " on v.id = t.version_id where v.bill_id = any(%s)"
    ),
    "opencivicdata_billsponsorship": (
        "select t.* from os.opencivicdata_billsponsorship t where t.bill_id = any(%s)"
    ),
}


_BY_JURISDICTION = {
    "opencivicdata_jurisdiction",
    "opencivicdata_legislativesession",
    "opencivicdata_organization",
}


def record(conn: Any, state: str, session: str, limit: int) -> dict[str, list[Any]]:
    j = JURISDICTIONS[state].id
    cur = conn.cursor()
    cur.execute(
        "select b.id from os.opencivicdata_bill b join os.opencivicdata_legislativesession s"
        " on s.id = b.legislative_session_id where s.jurisdiction_id = %s and s.identifier = %s"
        " order by b.identifier limit %s",
        (j, session, limit),
    )
    bills = [r[0] for r in cur.fetchall()]
    out: dict[str, list[Any]] = {}
    for table, sql in _QUERIES.items():
        cur.execute(
            f"select coalesce(json_agg(row_to_json(t) order by t.id), '[]') from ({sql}) t",
            (j if table in _BY_JURISDICTION else bills,),
        )
        value = cur.fetchone()[0]
        out[table] = json.loads(value) if isinstance(value, str) else value
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args(argv)
    url = os.environ.get("OS_DATABASE_URL") or os.environ.get("STAGING_DATABASE_URL")
    if not url:
        print("set OS_DATABASE_URL or STAGING_DATABASE_URL", file=sys.stderr)
        return 2
    conn = connect(url)
    try:
        data = record(conn, args.state.lower(), args.session, args.limit)
    finally:
        conn.close()
    json.dump(data, sys.stdout, indent=1, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
