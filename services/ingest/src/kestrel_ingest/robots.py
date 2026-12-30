"""robots.txt read the way RFC 9309 says (AGENTS.md rule 12, decision 0314).

Python's `urllib.robotparser` misreads real legislature files in three ways, and Kestrel
fetched paths the sites disallow because of it:

* A blank line after `User-agent:` ends the record, so the whole group is dropped
  (www.oklegislature.gov: `User-agent: *`, a blank line, `Disallow: /`).
* `*` and `$` are read literally (leg.colorado.gov: `Disallow: /bill_files/*/download`).
* The first matching line wins, not the longest (sutra.oslpr.org: `Allow: /` before
  `Disallow: /SutraFilesGen/*`).

This module is the one reading of robots.txt for every Kestrel fetcher. It uses only the
standard library and imports nothing from Kestrel, so the Open States image carries a
byte-identical copy (`infra/openstates/kestrel_robots.py`; a test keeps the two the same).

The rules, from RFC 9309:

* A group is one or more consecutive `User-agent` lines and the rules after them, up to the
  next `User-agent` line that follows a rule. Blank lines, comments, and other lines
  (`Sitemap`) end nothing.
* The crawler's product token (`kestrel` for `Kestrel/0.1 (+https://...)`) is matched to each
  group's user agents without regard to case. Every group that names it is merged; when none
  does, every `*` group is merged; when there is no `*` group either, everything is allowed.
* The rule whose path matches the most octets wins, and `Allow` wins a tie. `*` matches any
  run of characters, and `$` at the end anchors the end of the path. An empty `Disallow` or
  `Allow` is no rule. Paths compare after percent-encoding is made uniform.
* `/robots.txt` itself is always allowed.

`Crawl-delay` is not in the RFC. It is read from the same groups the rules come from, and the
longest delay among them is used (ilga.gov puts its delay in a second `*` group, decision 0188).

What a fetch status means (RFC 9309 section 2.3.1) is the caller's to decide, because the
callers fetch robots.txt differently; `allow_all()` and `disallow_all()` build the two fixed
answers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
# Characters that stay as they are in a path: unreserved, the RFC 3986 reserved set, and `%`
# (handled on its own). `*` and `$` are in the reserved set, so a pattern keeps them.
_KEEP = _UNRESERVED | frozenset(":/?#[]@!$&'()*+,;=")
_HEX = frozenset("0123456789abcdefABCDEF")


def product_token(user_agent: str) -> str:
    """The product token robots.txt groups name, in lower case: 'kestrel' for
    'Kestrel/0.1 (+https://...)'. RFC 9309 allows only letters, '_' and '-' in it."""
    m = re.match(r"\s*([A-Za-z_-]+)", user_agent)
    return m.group(1).lower() if m else ""


def normalize(path: str) -> str:
    """`path` with percent-encoding made uniform, so '/a%7eb', '/a~b' and '/a%7Eb' compare
    equal: an encoded unreserved character is decoded, other escapes get upper-case hex, and a
    character outside the URL set (a space, a non-ASCII letter) is encoded as UTF-8."""
    out: list[str] = []
    i = 0
    while i < len(path):
        ch = path[i]
        if ch == "%" and i + 2 < len(path) and path[i + 1] in _HEX and path[i + 2] in _HEX:
            decoded = chr(int(path[i + 1 : i + 3], 16))
            out.append(decoded if decoded in _UNRESERVED else "%" + path[i + 1 : i + 3].upper())
            i += 3
            continue
        if ch in _KEEP:
            out.append(ch)
        elif ch == "%":
            out.append("%25")
        else:
            out.extend(f"%{b:02X}" for b in ch.encode("utf-8"))
        i += 1
    return "".join(out)


@dataclass(frozen=True)
class _Rule:
    allow: bool
    pattern: str  # normalized
    regex: re.Pattern[str]

    @classmethod
    def make(cls, allow: bool, value: str) -> _Rule:
        pattern = normalize(value)
        anchored = pattern.endswith("$")
        body = pattern[:-1] if anchored else pattern
        expr = ".*".join(re.escape(part) for part in body.split("*"))
        return cls(allow, pattern, re.compile(expr + ("$" if anchored else ""), re.DOTALL))


@dataclass
class _Group:
    agents: list[str] = field(default_factory=list)  # product tokens, lower case, or '*'
    rules: list[_Rule] = field(default_factory=list)
    delays: list[float] = field(default_factory=list)


def _agent(value: str) -> str:
    value = value.strip()
    if value.startswith("*"):
        return "*"
    return product_token(value)


@dataclass(frozen=True)
class RobotsTxt:
    groups: tuple[_Group, ...] = ()
    everything: bool | None = None  # True: allow all; False: disallow all; None: read groups

    @classmethod
    def allow_all(cls) -> RobotsTxt:
        return cls(everything=True)

    @classmethod
    def disallow_all(cls) -> RobotsTxt:
        return cls(everything=False)

    def _selected(self, user_agent: str) -> list[_Group]:
        token = product_token(user_agent)
        named = [g for g in self.groups if token and token in g.agents]
        return named or [g for g in self.groups if "*" in g.agents]

    def can_fetch(self, user_agent: str, url: str) -> bool:
        """Whether `user_agent` may fetch `url` (a full URL or a path)."""
        if self.everything is not None:
            return self.everything
        parts = urlsplit(url)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        path = normalize(path)
        if path == "/robots.txt":
            return True
        best: _Rule | None = None
        for group in self._selected(user_agent):
            for rule in group.rules:
                if not rule.regex.match(path):
                    continue
                if (
                    best is None
                    or len(rule.pattern) > len(best.pattern)
                    or (len(rule.pattern) == len(best.pattern) and rule.allow and not best.allow)
                ):
                    best = rule
        return best is None or best.allow

    def crawl_delay(self, user_agent: str) -> float | None:
        """The longest `Crawl-delay` in the groups whose rules apply to `user_agent`."""
        if self.everything is not None:
            return None
        delays = [d for g in self._selected(user_agent) for d in g.delays]
        return max(delays) if delays else None


def parse(text: str) -> RobotsTxt:
    """The groups of a robots.txt file's text."""
    groups: list[_Group] = []
    current: _Group | None = None
    in_agents = False
    for raw in text.lstrip("﻿").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue  # a blank line, a comment, or no field: it ends nothing
        name, value = (part.strip() for part in line.split(":", 1))
        name = name.lower()
        if name in ("user-agent", "useragent", "user agent"):
            if current is None or not in_agents:
                current = _Group()
                groups.append(current)
            current.agents.append(_agent(value))
            in_agents = True
        elif name in ("allow", "disallow"):
            in_agents = False
            if current is None or not value:
                continue  # a rule before any user agent, or an empty one: no rule
            current.rules.append(_Rule.make(name == "allow", value))
        elif name in ("crawl-delay", "crawldelay"):
            in_agents = False
            if current is None:
                continue
            try:
                delay = float(value)
            except ValueError:
                continue
            if delay >= 0:
                current.delays.append(delay)
        # Sitemap and unknown fields are not part of a group and end nothing.
    return RobotsTxt(tuple(groups))
