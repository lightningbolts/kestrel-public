"""Louisiana Legislature URLs (K-134). Every one is a public page on the legislature's own site,
with no key (AGENTS.md rule 1). Both hosts answer robots.txt with 404, so nothing is disallowed;
the runner still goes through `PoliteClient` (robots.txt, 1 request per second, rule 13).

A session has a code the site uses everywhere: '26RS' is the 2026 regular session and '251ES' the
first extraordinary session of 2025. Open States names the same sessions '2026' and '2025s1', and
those are the `core.sessions` identifiers (each Louisiana session numbers its own bills).
"""

from __future__ import annotations

import re
from datetime import date

SITE = "https://www.legis.la.gov/legis/"
DOCS = "https://legis.la.gov/LegisDocs/"

_REGULAR = re.compile(r"^(\d{4})$")
_EXTRA = re.compile(r"^(\d{4})s(\d)$")


def session_code(identifier: str) -> str | None:
    """The site's code for a `core.sessions` identifier: '2026' -> '26RS', '2025s1' ->
    '251ES'. None for an identifier of another form."""
    if m := _REGULAR.match(identifier):
        return f"{m[1][2:]}RS"
    if m := _EXTRA.match(identifier):
        return f"{m[1][2:]}{m[2]}ES"
    return None


def session_year(identifier: str) -> int:
    return int(identifier[:4])


def bill_search(code: str) -> str:
    """The bill search form. Its instrument type list gives each type's highest number
    ('HB-1259'), so one request lists every bill of the session."""
    return f"{SITE}BillSearch.aspx?sid={code}"


def bill_info(code: str, bill: str) -> str:
    """One bill's page: title, authors, history, and its document menus ('HB1')."""
    return f"{SITE}BillInfo.aspx?s={code}&b={bill}"


def bill_docs(instrument: str, kind: str) -> str:
    """The full list behind one document menu ('votes', 'text', 'authors'). The bill page's
    menu shows at most 20 entries, then links here."""
    return f"{SITE}BillDocs.aspx?i={instrument}&t={kind}"


def document(doc_id: str) -> str:
    """A document (a floor vote PDF, a bill version) by its id."""
    return f"{SITE}ViewDocument.aspx?d={doc_id}"


def daily_actions(code: str, chamber: str, day: date) -> str:
    """The Daily Legislative Actions PDF of one chamber ('h' or 's') for one day, as
    `LastLegs.htm` links it."""
    return f"{DOCS}{code}/lastlegs/{chamber}{day:%m%d}.pdf"
