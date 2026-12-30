"""The Wyoming Legislature's keyless OData API, `api.wyoleg.gov` (K-137).

The API is the one the wyoleg.gov site itself calls. It is not documented, so the parser checks
every payload's shape and stops with a clear error when it changes (decision 0149, section 1).
The host has no robots.txt (404 on 2026-11-26), sends no ETag or Last-Modified, and answers
quickly: a whole session's list is about 45 KB.

Two requests are all the runner needs:

* `bill_list(year, since)`: every bill of a regular session with its last action, filtered on
  `lastActionDate` when `since` is given. This is the change list.
* `bill(year, number)`: one bill with its actions, roll calls (named), sponsors, documents and
  vetoes. `select` leaves out the four HTML copies of the bill text, digest, summary and fiscal
  note, which make the full answer ten times larger.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import quote

BASE = "https://api.wyoleg.gov/v1/odata"
DOCUMENTS = "https://wyoleg.gov/"  # the site's own base for the API's document paths

LIST_FIELDS = "billNum,lastActionDate,lastAction,billStatus"
BILL_FIELDS = ",".join(
    (
        "bill",
        "year",
        "billType",
        "catchTitle",
        "billTitle",
        "billStatus",
        "lastAction",
        "lastActionDate",
        "specialSessionValue",
        "signedDate",
        "effectiveDate",
        "chapter",
        "enrolledNumber",
        "introduced",
        "substitute",
        "engrossedVersion",
        "enrolledAct",
        "billActions",
        "rollCalls",
        "sponsors",
    )
)
BILL_EXPAND = "substituteBills,vetoes"


def _q(text: str) -> str:
    return quote(text, safe="=,'():")


def bill_list(year: int, since: date | None = None) -> str:
    """The regular session's bills (special sessions have a `SpecialSessionValue`)."""
    where = f"Year eq {year} and SpecialSessionValue eq null"
    if since is not None:
        where += f" and lastActionDate ge {since.isoformat()}T00:00:00Z"
    return f"{BASE}/BillInformations?select={LIST_FIELDS}&filter={_q(where)}&orderby=billNum"


def bill(year: int, number: str) -> str:
    """One bill by its source number, 'HB0002'."""
    return (
        f"{BASE}/BillReferences?year={year}&billNumber={number}"
        f"&select={BILL_FIELDS}&expand={BILL_EXPAND}"
    )


def document(path: str) -> str:
    """A document URL from the API's relative path ('2026/Introduced/HB0002.pdf')."""
    return DOCUMENTS + quote(path.lstrip("/"), safe="/")
