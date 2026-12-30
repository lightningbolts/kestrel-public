"""The housing/house stem-collision rule for dashboard topic counts (K-1045, decision 0916).

A copy of the rule in apps/web/lib/data/stemCollision.ts and
kestrel_ingest.alerts.match. Its cases are shared with both in
packages/schema/fixtures/stem_collision_cases.json, so the copies cannot drift.
"""

from __future__ import annotations

import re

_BLOCKERS = ("house", "houses", "housed")
COLLISION_KEY_MARKER = " [housing is not house]"


def _has_word(text: str, word: str) -> bool:
    return re.search(rf"(?<![^\W_]){word}(?![^\W_])", text, re.IGNORECASE) is not None


def collides(q: str) -> bool:
    """True when the housing/house stem-collision rule applies to the query: the query contains
    the word housing and not house, houses or housed; quotes, `or` and `-` do not turn it off."""
    s = q.strip()[:200]
    return bool(s) and _has_word(s, "housing") and not any(_has_word(s, w) for w in _BLOCKERS)


def collision_case(alias: str, query: str) -> str:
    """The collision rule for bill `alias` against the tsquery expression `query`: a bill that
    says house, houses or housed in its title, description or subjects must still match after
    those words are rewritten to xhousex. Kept inside a case, as in the web app (decision 0910)."""
    text = (
        f"concat_ws(' ', {alias}.title, {alias}.description, core.subjects_text({alias}.subjects))"
    )
    all_text = (
        f"concat_ws(' ', {alias}.identifier, {alias}.title, {alias}.description, "
        f"core.subjects_text({alias}.subjects))"
    )
    return (
        f"(case when {text} ~* '\\mhouse[sd]?\\M'"
        f" then to_tsvector('english', regexp_replace({all_text},"
        f" '\\mhouse[sd]?\\M', 'xhousex', 'gi')) @@ {query}"
        " else true end)"
    )


def topic_key(query: str) -> str:
    """The key stored in ml.bill_topic_counts.query for a topic's words: the words themselves,
    plus a fixed marker when they collide, so an old count is not taken for a current one."""
    return f"{query}{COLLISION_KEY_MARKER}" if collides(query) else query


def topic_match(alias: str, query: str, flag: str) -> str:
    """The condition that bill `alias` matches a topic's tsquery `query`, with the collision rule
    when `flag` says the topic's words collide. The stem match stays a condition of its own, so
    Postgres can still use the search index; inside a case it reads every bill of the session."""
    return (
        f"{alias}.search @@ {query}"
        f" and (case when {flag} then {collision_case(alias, query)} else true end)"
    )
