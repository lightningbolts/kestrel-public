"""Hosts a legislature moved its files to (decision 0460).

A version URL whose host moved names the same document as before when nothing but the host
changed. Commit keeps such a version's text and records no `version.added` for it. A host counts
as moved only when it is in `HOST_MOVES`: no guessing from paths, no fuzzy matching. Scheme, port,
path, query and fragment must match exactly.

A host in `CASELESS_PATHS` serves one file under any case of its path (decision 0546). There, two
URLs whose paths differ only in case name one document: Open States stores the Arizona
Legislature's files as `.../57leg/2r/bills/hb2001p.pdf`, and the Legislature's own service names
the same file `.../57leg/2R/bills/hb2001p.pdf`. Everything but the path's case must still match.
"""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

# Old host -> new host. Lower case, no port.
HOST_MOVES: dict[str, str] = {
    "alison.legislature.state.al.us": "alaleg.gov",  # Alabama, decision 0459
}


# Hosts whose paths are not case-sensitive, each with the decision that shows it. Lower case.
CASELESS_PATHS: dict[str, str] = {
    "www.azleg.gov": "docs/decisions/0546-arizona-documents-through-legservice.md",
}


def _current_host(host: str) -> str:
    seen: set[str] = set()
    while host in HOST_MOVES and host not in seen:  # a host may move twice
        seen.add(host)
        host = HOST_MOVES[host]
    return host


def canonical_url(url: str) -> str:
    """The URL with a moved host replaced by its current host, and the path in lower case on a
    host in `CASELESS_PATHS`; any other URL unchanged."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return url
    if host is not None and _current_host(host) in CASELESS_PATHS:
        lowered = parts._replace(path=parts.path.lower())
        if lowered != parts:
            return canonical_url(urlunsplit(lowered))
    if host is None or host not in HOST_MOVES:
        return url
    netloc = parts.netloc
    userinfo, _, hostport = netloc.rpartition("@")
    port = f":{parts.port}" if parts.port is not None else ""
    new_netloc = (f"{userinfo}@" if userinfo else "") + _current_host(host) + port
    if hostport.lower() != host + port:  # an odd netloc (brackets, trailing dot): leave it be
        return url
    return urlunsplit(parts._replace(netloc=new_netloc))


def same_document(old_url: str, new_url: str) -> bool:
    """True when the two URLs are equal once a moved host is replaced by its new host."""
    return old_url == new_url or canonical_url(old_url) == canonical_url(new_url)


def old_urls(url: str) -> list[str]:
    """Every URL that names the same document as `url` under a host that moved to its host,
    `url` first, then, on a host in `CASELESS_PATHS`, the same URL with its path in lower case
    (the form Open States stores)."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return [url]
    if host is None:
        return [url]
    current = _current_host(host)
    out = [url]
    port = f":{parts.port}" if parts.port is not None else ""
    for old in HOST_MOVES:
        if old != host and _current_host(old) == current:
            cand = urlunsplit(parts._replace(netloc=old + port))
            if same_document(cand, url) and cand not in out:
                out.append(cand)
    if current in CASELESS_PATHS:
        for known in list(out):
            low = urlunsplit(urlsplit(known)._replace(path=urlsplit(known).path.lower()))
            if low not in out:
                out.append(low)
    return out
