"""Organizations by normalized name: core.orgs, core.org_aliases, core.org_match_queue
(spec section 18, decision 0324).

A source's organization name ('PFIZER, INC.', 'The Boeing Company') is normalized
(`normalize_org_name`) and matched to core.orgs in this order:

1. an org with that normalized name (following `merged_into` to the surviving org),
2. an alias in core.org_aliases a reviewer or the matcher set,
3. otherwise a new org with that name. When an older org's name is close (trigram similarity at
   least REVIEW_SIMILARITY), the pair waits in core.org_match_queue for a reviewer to merge or
   keep apart. A close name is never merged automatically: 'American Bankers Association' and
   'American Bakers Association' are two organizations.

The matcher returns how it matched, so a job can report its link rate.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Literal

REVIEW_SIMILARITY = 0.6

# Legal-form words dropped at the end of a name, repeatedly: 'ACME HOLDINGS CO., INC.' -> 'acme
# holdings'. 'holdings', 'group', and 'association' stay: they tell organizations apart.
_SUFFIXES = {
    "inc", "incorporated", "llc", "lllp", "llp", "lp", "ltd", "limited", "corp", "corporation",
    "co", "company", "plc", "pllc", "pc", "pa", "na", "sa", "ag", "nv", "bv", "gmbh", "lc",
}  # fmt: skip
# Where a name says it was or does business as another, only the first name is kept.
_ALSO_KNOWN = re.compile(
    r"\s*(?:\(|,|;|\s)\s*(?:f/?k/?a|formerly(?: known as)?|d/?b/?a|doing business as|"
    r"a/?k/?a)\b.*$",
    re.IGNORECASE,
)
_NON_WORD = re.compile(r"[^a-z0-9]+")


def normalize_org_name(raw: str) -> str:
    """'The Boeing Company' -> 'boeing'; 'AT&T Services, Inc.' -> 'at and t services'."""
    text = unicodedata.normalize("NFKD", raw or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = _ALSO_KNOWN.sub("", text).lower()
    # Periods join letters ('l.l.c.' -> 'llc', 'u.s.' -> 'us'); other punctuation splits words.
    text = text.replace("&", " and ")
    for mark in (".", "'", "’"):
        text = text.replace(mark, "")
    words = _NON_WORD.sub(" ", text).split()
    if words and words[0] == "the" and len(words) > 1:
        words = words[1:]
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    return " ".join(words)


How = Literal["existing", "alias", "new", "empty"]


@dataclass
class OrgMatcher:
    """Matches names for one job. Remembers each normalized name it saw, so a name repeated
    across thousands of filings costs one lookup."""

    source: str  # org_aliases.source / org_match_queue.source, e.g. 'lda'
    counts: dict[str, int] = field(default_factory=dict)
    _seen: dict[str, tuple[str | None, How]] = field(default_factory=dict)

    def forget(self) -> None:
        """Drops what the matcher remembers, after a rollback that may have undone its orgs."""
        self._seen.clear()

    def match(self, cur: Any, raw: str) -> tuple[str | None, How]:
        """The org id for `raw` and how it was found. Creates the org when none matches."""
        norm = normalize_org_name(raw)
        if not norm:
            return None, "empty"
        hit = self._seen.get(norm)
        if hit is not None:
            return hit
        found = _lookup(cur, norm)
        if found is not None:
            org_id, how = found
        else:
            org_id, how = _create(cur, raw, norm, self.source), "new"
        self._seen[norm] = (org_id, how)
        self.counts[how] = self.counts.get(how, 0) + 1
        return org_id, how


def _lookup(cur: Any, norm: str) -> tuple[str, How] | None:
    cur.execute(
        "select coalesce(m.id, o.id)::text from core.orgs o"
        " left join core.orgs m on m.id = o.merged_into where o.normalized_name = %s",
        (norm,),
    )
    row = cur.fetchone()
    if row is not None:
        return str(row[0]), "existing"
    cur.execute("select org_id::text from core.org_aliases where alias_normalized = %s", (norm,))
    row = cur.fetchone()
    if row is not None:
        return str(row[0]), "alias"
    return None


def _create(cur: Any, raw: str, norm: str, source: str) -> str:
    name = " ".join(raw.split())
    cur.execute(
        "insert into core.orgs (name, normalized_name) values (%s, %s)"
        " on conflict (normalized_name) do update set name = core.orgs.name returning id::text",
        (name, norm),
    )
    org_id = str(cur.fetchone()[0])
    cur.execute(
        "select id::text, similarity(normalized_name, %s) s from core.orgs"
        " where normalized_name %% %s and id <> %s and merged_into is null"
        " order by s desc limit 1",
        (norm, norm, org_id),
    )
    row = cur.fetchone()
    if row is not None and float(row[1]) >= REVIEW_SIMILARITY:
        cur.execute(
            "insert into core.org_match_queue (raw_name, normalized_name, candidate_org_id,"
            " score, source) values (%s, %s, %s, %s, %s)"
            " on conflict (normalized_name, source) do nothing",
            (name, norm, row[0], float(row[1]), source),
        )
    return org_id
