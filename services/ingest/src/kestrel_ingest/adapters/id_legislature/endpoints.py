"""The Idaho Legislature's public pages the adapter reads (K-155, decision 0245).

Both live under `/sessioninfo/`, which robots.txt allows for every agent. The list page carries
every measure of a session with its current status; a bill page carries the measure's whole
history with its roll calls inline. Neither answers with an ETag or a Last-Modified.
"""

from __future__ import annotations

HOST = "https://legislature.idaho.gov"


def status_list(year: int) -> str:
    """'2026 Legislation by Bill Number': every measure and its status, one page (3.5 MB)."""
    return f"{HOST}/sessioninfo/{year}/legislation/"


def bill(year: int, number: str) -> str:
    """One measure's page: 'H0500', 'SCR114'."""
    return f"{HOST}/sessioninfo/{year}/legislation/{number}/"
