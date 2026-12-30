"""Organization matching for PDC employers (K-245, decision 0329).

A PDC employer has a stable PDC id, so it resolves in this order:

1. the org that already carries its PDC id (`core.orgs.pdc_filer_id`);
2. the org whose normalized name, or an alias of it, equals the employer's normalized name
   (that org takes the PDC id when it has none);
3. otherwise a new org with the PDC id. When an org of another source has a close name
   (trigram similarity at or above REVIEW_THRESHOLD), the pair waits in core.org_match_queue
   for a reviewer to merge or keep apart; the new org is used meanwhile.
"""

from __future__ import annotations

import re
from typing import Any

from kestrel_ingest.lobbying.pdc import SOURCE
from kestrel_ingest.orgs import REVIEW_SIMILARITY as REVIEW_THRESHOLD
from kestrel_ingest.orgs import normalize_org_name as _shared_normalize

# A PDC employer name may carry the firm that subcontracted the lobbyist, or say it covers the
# employer's affiliates: 'CITY OF KIRKLAND (contracted through BMcConsulting)', 'Elevance
# Health, and its Affiliates'. Neither names a different organization.
_PAREN = re.compile(r"\((?:[^)]*\b(?:contracted|through|on behalf of)\b[^)]*)\)", re.I)
_TRAILER = re.compile(r"[\s,]+and\s+(?:its\s+)?(?:affiliates|subsidiaries)\s*$", re.I)


def normalize_org_name(name: str) -> str:
    """The shared normalized name (kestrel_ingest.orgs, the one the LD-2 job uses), after the PDC
    notes are dropped. Both sources must agree, since core.orgs.normalized_name is unique:
    'Washington Low Income Housing Alliance, Inc.' -> 'washington low income housing alliance'."""
    text = _PAREN.sub(" ", name or "")
    while True:
        cut = _TRAILER.sub("", text)
        if cut == text:
            break
        text = cut
    return _shared_normalize(text)


class OrgMatcher:
    """Resolves PDC employers to core.orgs ids for one run, with a per-run cache."""

    def __init__(self, cur: Any, source: str = SOURCE) -> None:
        self.cur = cur
        self.source = source  # names the review queue's rows
        self.cache: dict[str, str] = {}
        self.counts = {"org_by_pdc_id": 0, "org_by_name": 0, "org_new": 0, "org_queued": 0}

    def _live(self, org_id: str) -> str:
        # Follow a review's merges to the surviving org.
        for _ in range(10):
            self.cur.execute("select merged_into from core.orgs where id = %s", (org_id,))
            row = self.cur.fetchone()
            if not row or row[0] is None:
                return org_id
            org_id = str(row[0])
        return org_id

    def resolve_names(self, names: list[str]) -> dict[str, str]:
        """Org ids for clients a source names without a stable id (K-959): the org or alias with
        the same normalized name, found in one read, else a new org as in `resolve`."""
        norms = {name: normalize_org_name(name) for name in dict.fromkeys(names)}
        wanted = sorted({n for n in norms.values() if n and n not in self.cache})
        if wanted:
            self.cur.execute(
                "with recursive c(norm, id, merged_into, depth) as ("
                "  select o.normalized_name, o.id, o.merged_into, 0 from core.orgs o"
                "   where o.normalized_name = any(%s)"
                "  union all"
                "  select a.alias_normalized, o.id, o.merged_into, 0 from core.org_aliases a"
                "   join core.orgs o on o.id = a.org_id where a.alias_normalized = any(%s)"
                "  union all"
                "  select c.norm, o.id, o.merged_into, c.depth + 1 from c"
                "   join core.orgs o on o.id = c.merged_into where c.depth < 10)"
                " select norm, id::text from c where merged_into is null",
                (wanted, wanted),
            )
            for norm, org_id in self.cur.fetchall():
                self.cache.setdefault(str(norm), str(org_id))
        out: dict[str, str] = {}
        for name, norm in norms.items():
            if not norm:
                continue
            if norm not in self.cache:
                self._create(norm, name, norm, None)
            out[name] = self.cache[norm]
        return out

    def resolve(self, pdc_id: str, name: str) -> str | None:
        if pdc_id in self.cache:
            return self.cache[pdc_id]
        norm = normalize_org_name(name)
        if not norm:
            return None
        cur = self.cur
        cur.execute("select id from core.orgs where pdc_filer_id = %s", (pdc_id,))
        row = cur.fetchone()
        if row:
            self.counts["org_by_pdc_id"] += 1
            return self._keep(pdc_id, self._live(str(row[0])))
        cur.execute(
            "select o.id, o.pdc_filer_id from core.orgs o where o.normalized_name = %s"
            " union all select o.id, o.pdc_filer_id from core.org_aliases a"
            " join core.orgs o on o.id = a.org_id where a.alias_normalized = %s limit 1",
            (norm, norm),
        )
        row = cur.fetchone()
        if row:
            org_id = self._live(str(row[0]))
            if row[1] is None:
                cur.execute(
                    "update core.orgs set pdc_filer_id = %s where id = %s and pdc_filer_id is null",
                    (pdc_id, org_id),
                )
            self.counts["org_by_name"] += 1
            return self._keep(pdc_id, org_id)
        return self._create(pdc_id, name, norm, pdc_id)

    def _create(self, key: str, name: str, norm: str, pdc_id: str | None) -> str:
        cur = self.cur
        # A close name from another source (testimony) waits for review.
        cur.execute(
            "select id, similarity(normalized_name, %s) from core.orgs"
            " where pdc_filer_id is null and merged_into is null and normalized_name %% %s"
            " order by 2 desc limit 1",
            (norm, norm),
        )
        candidate = cur.fetchone()
        cur.execute(
            "insert into core.orgs (name, normalized_name, pdc_filer_id) values (%s, %s, %s)"
            " returning id",
            (name, norm, pdc_id),
        )
        org_id = str(cur.fetchone()[0])
        self.counts["org_new"] += 1
        if candidate and float(candidate[1]) >= REVIEW_THRESHOLD:
            cur.execute(
                "insert into core.org_match_queue"
                " (raw_name, normalized_name, candidate_org_id, score, source)"
                " values (%s, %s, %s, %s, %s) on conflict (normalized_name, source) do nothing",
                (name, norm, candidate[0], float(candidate[1]), self.source),
            )
            self.counts["org_queued"] += 1
        return self._keep(key, org_id)

    def _keep(self, pdc_id: str, org_id: str) -> str:
        self.cache[pdc_id] = org_id
        return org_id
