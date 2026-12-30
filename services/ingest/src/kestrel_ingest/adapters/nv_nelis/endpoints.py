"""NELIS URLs (K-135). Every path here is allowed by www.leg.state.nv.us/robots.txt, which
disallows only `*/Reports/*`, `/*.axd`, `*/ExhibitDocument/*`, `/App/Opinions/*`, and two old
fiscal note paths.

A session's pages live under `/App/NELIS/REL/<slug>/`, where the slug is NELIS's own name for
the session: `83rd2025` for the 2025 regular session, `36th2025Special` for a special session.
"""

from __future__ import annotations

import re
from urllib.parse import urlencode

HOST = "https://www.leg.state.nv.us"
ROOT = f"{HOST}/App/NELIS/REL"

# The bill tree's top nodes: every Assembly measure (AB, AJR, ACR, AR, and initiative
# petitions), then every Senate measure.
TREE_NODES = {"assembly": 1000, "senate": 2000}

_REGULAR = re.compile(r"^(\d+)(?:st|nd|rd|th)(\d{4})$")
_SPECIAL = re.compile(r"^(\d+)(?:st|nd|rd|th)(\d{4})Special$")


def session_identifier(slug: str) -> str:
    """The core.sessions identifier Open States gives a NELIS session: '83rd2025' -> '83',
    '36th2025Special' -> '2025Special36'. Bills are numbered per session, so this is also the
    numbering session (rule 6)."""
    if m := _REGULAR.match(slug):
        return m[1]
    if m := _SPECIAL.match(slug):
        return f"{m[2]}Special{m[1]}"
    raise ValueError(f"not a NELIS session slug: {slug!r}")


def session_year(slug: str) -> int:
    m = _REGULAR.match(slug) or _SPECIAL.match(slug)
    if not m:
        raise ValueError(f"not a NELIS session slug: {slug!r}")
    return int(m[2])


def _q(path: str, **params: object) -> str:
    return f"{path}?{urlencode(params)}"


def tree(slug: str, node: int) -> str:
    """JSON: one row per bill under a tree node, {"Id": <bill key>, "text": "AB1", ...}."""
    return _q(f"{ROOT}/{slug}/NavTree/GetBillHierarchy", id=node)


def tab(slug: str, bill_key: int, name: str) -> str:
    """One tab of a bill page, as the page itself loads it: 'Overview', 'Text', 'Votes'."""
    return _q(f"{ROOT}/{slug}/Bill/FillSelectedBillTab", selectedTab=name, billKey=bill_key)


def bill_page(slug: str, bill_key: int) -> str:
    """The bill page a person opens (for links; the runner reads the tabs)."""
    return f"{ROOT}/{slug}/Bill/{bill_key}/Overview"


def path_of(url: str) -> str:
    """A NELIS link as served ('/App/NELIS/...', with &amp; already unescaped) made absolute."""
    return url if url.startswith("http") else f"{HOST}{url}"
