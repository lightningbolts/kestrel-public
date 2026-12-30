"""Record Arizona legservice fixtures once (AGENTS.md rule 14, decision 0540).

    cd services/ingest
    ARIZONA_API_USER=... ARIZONA_API_PASSWORD=... \\
        uv run python -m kestrel_ingest.adapters.az_legservice.record <out dir> \\
        [--session 130] [--since 2026-04-01] [--day 2026-03-11] [--testimony] [BILL ...]

The credentials come from the environment (or the worker's key file); nothing here prints or
writes them. Every file is the SOAP response body exactly as received; each printed line has
the key-free call URL, the HTTP status and the size. Pacing is 1 call every 2 seconds, with the
Kestrel User-Agent. About 40 calls with the defaults, so under two minutes.

It writes, for one session (default 130, the 57th Legislature's 2nd Regular Session of 2026,
which has every kind of action; its bills end in a signature, a veto or a death):

* `Sessions.xml`, to map the service's SessionIDs to Kestrel's session identifiers;
* `BillsBySessionID-<session>.xml`, every bill of the session (can be a few MB: the tests keep
  a trimmed copy);
* `BillsUpdated-<session>-<since>.xml`, the bills updated since `--since`, in ISO form, and the
  same in US form (`MM/DD/YYYY`), to learn which date form the service reads;
* for each bill (defaults below): `BillInfo`, `StandingByBillNum`, `FloorActionsByBill`,
  `DocumentsByBillNum`, `FloorVotesByBill` and `StandingVoteForBillNum`, as
  `<Operation>-<session>-<bill>.xml`;
* `AgendaBySessionIDFromDate-<session>-<day>.xml` and `CalendarsFromDate-<session>-<day>.xml`
  from `--day`, for the agenda and calendar hints.

With `--testimony` (K-497) it records instead, for the same session: `Sessions.xml`, then
`RequestToSpeakBySessionIDBillNum-<session>-<bill>.xml` for each bill, and
`RequestToSpeakBySessionIDFromDate-<session>-<day>.xml` and
`ForAgainstNeutralBySessionIDFromDate-<session>-<day>.xml` from `--day`. These answers name the
people who signed in to speak: they are public, and decision 0522 keeps such pages raw only, so
the tests assert on organizations and counts and no table holds a name (rule 11). Nothing is
printed but each file's call URL, status and size.

A refused login stops at the first call. Any other SOAP fault is printed, with its text, and
recording goes on.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.az_legservice import endpoints
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT

# Bills of the 57th Legislature, 2nd Regular Session: first bills of each chamber, a veto, two
# signatures, resolutions and memorials (Kestrel's production rows, 2026-12-04).
DEFAULT_BILLS = (
    "HB2001",
    "SB1001",
    "HB2003",  # vetoed
    "SB1216",  # signed
    "HB4161",  # signed, a strike-everything bill number range
    "HCR2001",
    "SCM1001",
    "HR2001",
)
PER_BILL = (
    *endpoints.PER_BILL,
    endpoints.DOCUMENTS,
    endpoints.FLOOR_VOTES,
    endpoints.STANDING_VOTES,
)


def _us(day: str) -> str:
    y, m, d = day.split("-")
    return f"{m}/{d}/{y}"


def _flag(argv: list[str], name: str, default: str | None) -> tuple[list[str], str | None]:
    if name not in argv:
        return argv, default
    i = argv.index(name)
    return argv[:i] + argv[i + 2 :], argv[i + 1]


def main(argv: list[str]) -> int:
    argv, session = _flag(argv, "--session", "130")
    argv, since = _flag(argv, "--since", "2026-04-01")
    argv, day = _flag(argv, "--day", "2026-03-11")
    testimony = "--testimony" in argv
    argv = [a for a in argv if a != "--testimony"]
    if not argv or argv[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    creds = endpoints.credentials()
    if creds is None:
        print(
            f"no {endpoints.USER_VAR} or {endpoints.PASSWORD_VAR}: nothing recorded "
            "(decision 0045)",
            file=sys.stderr,
        )
        return 1
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    bills = [b.replace(" ", "").upper() for b in argv[1:]] or list(DEFAULT_BILLS)
    api = endpoints.AzLegHttp(FIXTURE_RECORDING_USER_AGENT, *creds, min_interval=2.0)

    def save(name: str, op: str, params: Mapping[str, Any]) -> None:
        url = endpoints.call_url(op, params)
        try:
            resp = api.call(op, params)
        except endpoints.SoapFault as e:
            print(f"{name}: fault: {e}")
            return
        except OSError as e:
            print(f"{name}: failed: {e}")
            return
        print(f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {url}")
        (out / name).write_bytes(resp.body)

    try:
        save("Sessions.xml", endpoints.SESSIONS, {})
        sid = int(str(session))
        assert since is not None and day is not None
        if testimony:
            for bill in bills:
                op = endpoints.REQUEST_TO_SPEAK
                save(f"{op}-{sid}-{bill}.xml", op, {"SessionID": sid, "BillNum": bill})
            for op in (endpoints.REQUEST_TO_SPEAK_FROM, endpoints.POSITIONS_FROM):
                save(f"{op}-{sid}-{day}.xml", op, {"SessionID": sid, "StartDate": day})
            print(f"done: {len(list(out.iterdir()))} files in {out}")
            return 0
        save(f"BillsBySessionID-{sid}.xml", endpoints.BILLS_BY_SESSION, {"SessionID": sid})
        for form in (since, _us(since)):
            save(
                f"BillsUpdated-{sid}-{form.replace('/', '')}.xml",
                endpoints.BILLS_UPDATED,
                {"SessionID": sid, "UpdatedDate": form},
            )
        for bill in bills:
            for op in PER_BILL:
                save(f"{op}-{sid}-{bill}.xml", op, {"SessionID": sid, "BillNum": bill})
        for op in (endpoints.AGENDAS_FROM, endpoints.CALENDARS_FROM):
            save(f"{op}-{sid}-{day}.xml", op, {"SessionID": sid, "StartDate": day})
    except endpoints.CredentialsRejected as e:
        print(f"the service refused the credentials: {e}", file=sys.stderr)
        return 1
    print(f"done: {len(list(out.iterdir()))} files in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
