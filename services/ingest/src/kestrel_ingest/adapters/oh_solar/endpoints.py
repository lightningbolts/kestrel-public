"""SOLAR API URLs (`search-prod.lis.state.oh.us/api/v2/`), the Ohio General Assembly's own
keyless JSON API behind legislature.ohio.gov. robots.txt allows every path (checked
2026-11-26)."""

from __future__ import annotations

from datetime import date

BASE = "https://search-prod.lis.state.oh.us"
API = f"{BASE}/api/v2"


def assemblies() -> str:
    """Every general assembly with its start and end dates."""
    return f"{API}/"


def legislation(ga: str) -> str:
    """One row per bill and resolution, with its `revno` (about 6 MB, 460 KB gzipped). It has
    no conditional GET and no filter."""
    return f"{API}/{ga}/legislation/"


def versions(ga: str, number: str) -> str:
    return f"{API}/{ga}/legislation/{number}/"


def actions(ga: str, number: str) -> str:
    return f"{API}/{ga}/legislation/{number}/actions/"


def meetings(ga: str, number: str) -> str:
    return f"{API}/{ga}/legislation/{number}/meetings/"


def calendars(ga: str, chamber: str) -> str:
    """'house' or 'senate': every floor calendar with its date and `revno`."""
    return f"{API}/{ga}/calendars/{chamber}/"


def committee_meetings(ga: str, chamber: str, day: date) -> str:
    """'house' or 'senate': the committee meetings on or after `day`."""
    return f"{API}/{ga}/committees/meetings/{chamber}/{day.isoformat()}"


def legislators(ga: str) -> str:
    return f"{API}/{ga}/legislators/"


def absolute(path: str) -> str:
    """The API's own links are paths ('/api/v2/...')."""
    return path if path.startswith("http") else f"{BASE}{path}"
