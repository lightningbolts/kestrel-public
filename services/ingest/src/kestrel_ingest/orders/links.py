"""Turn a source's link into an absolute URL (K-169).

The state list pages link to PDFs with relative paths and, in South Dakota, spaces in the path.
`urljoin` resolves the path and `quote` encodes the spaces, so the URL is the one the fetcher
stores and the one a later run compares with.
"""

from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit


def absolute(page_url: str, href: str) -> str:
    url = urljoin(page_url, html.unescape(href.strip()))
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=quote(parts.path, safe="/%")))


def next_page(page_url: str, body: str) -> str | None:
    """The next page of a list whose pager links `?page=N`, or None on the last page (K-567).

    The parser reads the pager's own largest page number, so a list that grows a page is
    followed to the new end without a hard-coded count. The loader keeps its own page guard.
    """
    pages = [int(n) for n in re.findall(r"[?&]page=(\d+)", body)]
    parts = urlsplit(page_url)
    current = int(parse_qs(parts.query).get("page", ["0"])[0])
    if not pages or current >= max(pages):
        return None
    query = dict(parse_qsl(parts.query))
    query["page"] = str(current + 1)
    return urlunsplit(parts._replace(query=urlencode(query)))
