"""The Maryland General Assembly's own pages and files, on mgaleg.maryland.gov (decision 0149).

The host has no robots.txt (404 on 2026-11-26), so every path is allowed; the client still paces
at 1 request per second and sends the rule 13 User-Agent. No key, no login.

A session code is the Assembly's own: '2026RS' for the 2026 regular session, '2026S1' for the
first special session of 2026.
"""

from __future__ import annotations

import json

HOST = "https://mgaleg.maryland.gov"
CHAMBERS = ("house", "senate")


def legislation_json(code: str) -> str:
    """The master list: every bill of the session with its milestones (8 MB in session)."""
    return f"{HOST}/{code}/misc/billsmasterlist/legislation.json"


def details(bill: str, code: str) -> str:
    """A bill's page, with its full history: `bill` as the master list writes it ('HB0001')."""
    return f"{HOST}/mgawebsite/Legislation/Details/{bill.lower()}?ys={code}"


def check_proceedings() -> str:
    """The floor page's own change check: POST, JSON in, `{"ProceedingsChanged": bool}` out. The
    page polls it every 15 seconds."""
    return f"{HOST}/mgawebsite/FloorActions/CheckProceedingsChanged"


def check_body(chamber: str) -> bytes:
    return json.dumps({"id": chamber, "viewPage": "FollowBothChambers"}).encode()


def proceedings(chamber: str) -> str:
    """A chamber's live floor proceedings, the fragment the floor page loads. HTTP 500 out of
    session."""
    return f"{HOST}/mgawebsite/FloorActions/GetProceedings/{chamber}?viewPage=FollowBothChambers"


def absolute(path: str) -> str:
    """A link from a bill page ('/2026RS/votes/house/0062.pdf') as a URL."""
    return path if path.startswith("http") else f"{HOST}{path}"
