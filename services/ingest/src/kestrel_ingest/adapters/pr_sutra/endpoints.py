"""SUTRA URLs (`sutra.oslpr.org`, run by the Oficina de Servicios Legislativos).

robots.txt allows everything for `*` except `/SutraFiles/*`, `/SutraFilesGen/*` (the bill and
report documents), `/admin` and `/login`. Kestrel reads only the two pages below, and lists the
documents a measure page names without fetching them.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

BASE = "https://sutra.oslpr.org"
PER_PAGE = 50  # the largest page the search form offers (5, 10, 20, 50)


def event_list(since: date, until: date, page: int = 1) -> str:
    """Measures with an event dated from `since` to `until`, 50 a page, in the 'Progreso' view
    (the lighter of the two list views; it names each measure but not its events)."""
    query = {
        "fecha_evento_desde": since.isoformat(),
        "fecha_evento_hasta": until.isoformat(),
        "per_page": PER_PAGE,
    }
    if page > 1:
        query["page"] = page
    return f"{BASE}/medidas?{urlencode(query)}"


def measure(sutra_id: int) -> str:
    """One measure's page: its number, cuatrienio, filing date, title, events and authors."""
    return f"{BASE}/medidas/{sutra_id}"


def document(path: str) -> str:
    """A document link as the page prints it ('/SutraFilesGen/152806/PC0164.doc'), made
    absolute. Listed as a version or a document, never fetched (robots.txt)."""
    return path if path.startswith("http") else f"{BASE}{path}"
