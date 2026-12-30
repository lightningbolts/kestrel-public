"""The related_bills job: bills whose text overlaps this bill's (K-54, decision 0065).

MinHash on 5-word shingles, the second pass of spec section 9's M3 plan, with no embeddings and
no network. Each bill's newest version with text gets a signature of SIGNATURE_SIZE minimum hash
values in `core.bill_minhash`, split into BANDS band keys of ROWS values each. Bills that share a
band key are candidates; the share of equal signature values estimates the Jaccard overlap of the
two shingle sets. Each bill lists up to TOP bills in its own jurisdiction and TOP in others, in
`core.related_bills`. Cross-state containment can qualify and promote a match, but the
stored percentage always estimates Jaccard (decision 0763).

The job writes only rows that change, so a rerun on the same text writes nothing. When a bill
gets a new signature, it queues the job for the bills it matched (with notify off, a recheck),
so they list it back.

Reads (K-706, decision 0687). A bill's own job (notify on: a text publish, the backfill) whose
signature is the one stored compares nothing new, so it stops after reading the signature: no
candidate read. A recheck always runs, and has its own dedupe key, so a bill's own job waiting
never swallows it. The candidate read counts each candidate's equal signature values in the
database and sends only the candidates that qualify, with no signature, joining core.bills only
for those: before, it sent every bill that shared a band (24 million rows in eleven days) and
looked up each one's bill. It also sends only the rows the job reads (K-1050): the best TOP of
each group and the best MAX_NOTIFY overall, ranked in the database by the same order, so at
most 60 rows instead of every qualifying candidate.
"""

from __future__ import annotations

import hashlib
import random
import re
from collections.abc import Sequence
from typing import Any, Protocol

from kestrel_ingest.backfill.seed import STATES
from kestrel_ingest.text import prior_session

MINHASH_VERSION = "k855-minhash-v2"
KIND = "related_bills"
PRIORITY = 6
SHINGLE = 5
BANDS = 63
ROWS = 2
SIGNATURE_SIZE = BANDS * ROWS
MIN_SIMILARITY = 0.25
MIN_CONTAINMENT = 0.65
# Generic phrases can dominate tiny bills or be amplified by a large size ratio (0769).
MIN_CONTAINMENT_SHINGLES = 100
MIN_EMBEDDED_SAME = 20
TOP = 10
MAX_CANDIDATES = 5_000
MAX_NOTIFY = 50
# The fewest equal signature values that reach MIN_SIMILARITY, by the same float division as
# `similarity`: 32 of 126 (31/126 is just under 0.25).
MIN_SAME = next(k for k in range(SIGNATURE_SIZE + 1) if k / SIGNATURE_SIZE >= MIN_SIMILARITY)
# Text past this is left out of the signature, so a 1,000-page budget bill stays quick.
MAX_CHARS = 200_000

_PRIME = (1 << 61) - 1
_rng = random.Random(54)
_PERMS = [(_rng.randrange(1, _PRIME), _rng.randrange(0, _PRIME)) for _ in range(SIGNATURE_SIZE)]
_WORD = re.compile(r"[a-z0-9]+")
_PLACE = re.compile(
    r"\b(?:(?:the )?(?:state|commonwealth|territory) of )?(?:"
    + "|".join(state.name.lower() for state in STATES)
    + r"|united states(?: of america)?|commonwealth)\b"
)
_ENACTING = re.compile(
    r"\b(?:be it (?:enacted|resolved)|it is hereby enacted) by [^.:;]{1,220}?(?:"
    r"(?:,? as follows|,? that)\b|[:.;])"
    r"|\b(?:the people of (?:the state of )?[^.:;]{1,100}?|"
    r"(?:the )?(?:general assembly|legislature) of [^.:;]{1,80}?)"
    r" (?:do )?enacts?(?: as follows| that)?\b"
)
_CITATION = re.compile(
    r"(?:\b(?:new section[.]? )?(?:sections?|sec|chapter|article|title|rcw|ors|"
    r"u[.]?s[.]?c)[.]? *|§+ *)?\b\d+[a-z]?(?:[.:-]\d+[a-z]?)*\b(?: *\([a-z0-9]+\))*"
)
# Strip the drafting instructions around a citation before forming windows across it.
_FORMULA = re.compile(
    r"\b(?:of the (?:general laws|revised statutes|consolidated laws)|"
    r"(?:is|are) (?:hereby )?amended (?:to read as follows|by adding (?:a new|the following)"
    r" (?:section|subsection|paragraph))|"
    r"this act (?:shall )?takes? effect (?:immediately|upon (?:its )?passage))\b"
)


# Windows made entirely of structural words recur across unrelated short bills.
_STRUCTURE = frozenset("number jurisdiction the of in and to a an section chapter".split())


class _Reader(Protocol):
    def get(self, key: str) -> bytes: ...


def _h64(text: str) -> int:
    return int.from_bytes(hashlib.blake2b(text.encode(), digest_size=8).digest(), "big")


def _int32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v >= 1 << 31 else v


def shingles(text: str) -> set[int]:
    """Hash policy wording after folding jurisdiction names and statutory references."""
    text = " ".join(text[:MAX_CHARS].lower().split())
    text = _ENACTING.sub(" ", text)
    text = _PLACE.sub(" jurisdiction ", text)
    text = _CITATION.sub(" number ", text)
    words = _WORD.findall(_FORMULA.sub(" ", text))
    if len(words) < SHINGLE:
        return set() if _STRUCTURE.issuperset(words) else {_h64(" ".join(words)) & _PRIME}
    return {
        _h64(" ".join(window)) & _PRIME
        for i in range(len(words) - SHINGLE + 1)
        if not _STRUCTURE.issuperset(window := words[i : i + SHINGLE])
    }


def signature(hashes: set[int]) -> list[int]:
    """SIGNATURE_SIZE minimum hash values, each kept as a signed 32-bit integer."""
    xs = list(hashes)
    return [_int32(min([(a * x + b) % _PRIME for x in xs])) for a, b in _PERMS]


def bands(sig: Sequence[int]) -> list[int]:
    """One band key per BANDS slices of ROWS values, as signed 64-bit integers."""
    out = []
    for i in range(BANDS):
        part = ",".join(str(v) for v in sig[i * ROWS : (i + 1) * ROWS])
        v = _h64(f"{i}:{part}")
        out.append(v - (1 << 64) if v >= 1 << 63 else v)
    return out


def similarity(a: Sequence[int], b: Sequence[int]) -> float:
    return sum(1 for x, y in zip(a, b, strict=True) if x == y) / SIGNATURE_SIZE


def queue_related(cur: Any, bill_id: str, notify: bool = True, priority: int = PRIORITY) -> int:
    """Queue one related_bills job for a bill (deduplicated while it waits)."""
    return queue_related_many(cur, [bill_id], notify, priority)


def queue_related_many(
    cur: Any, bill_ids: list[str], notify: bool = True, priority: int = PRIORITY
) -> int:
    """`queue_related` for many bills in one statement (decision 0313). A recheck (notify off)
    is deduplicated apart from a bill's own job: its own job skips an unchanged signature, and a
    recheck must still run."""
    if not bill_ids:
        return 0
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " select %s, jsonb_build_object('bill_id', b, 'notify', %s::boolean), %s || b || %s, %s"
        " from unnest(%s::text[]) with ordinality x(b, i) order by i on conflict do nothing",
        (
            KIND,
            notify,
            f"{KIND}:",
            "" if notify else ":recheck",
            priority,
            [str(b) for b in bill_ids],
        ),
    )
    return int(cur.rowcount)


# Limit the GIN read before counting. Materialize the counts so the containment test
# and ranking never repeat the 126 comparisons. Read the target size once by primary key.
_RANKED = f"""
with candidates as materialized (
    select m.bill_id, m.version_id, m.shingles,
           (select count(*)::int from unnest(m.signature, %s::integer[]) x(a, o)
             where x.a = x.o) as same
      from core.bill_minhash m
     where m.bands && %s::bigint[] and m.bill_id <> %s and m.minhash_version = %s
     limit %s
), scores as (
    select c.*, least(1.0, c.same::float8 * (c.shingles + target.shingles)
           / (({SIGNATURE_SIZE} + c.same) * least(c.shingles, target.shingles))) as containment
      from candidates c
      cross join (select shingles from core.bill_minhash where bill_id = %s) target
     where c.same >= {MIN_SAME}
        or (c.same >= {MIN_EMBEDDED_SAME}
            and least(c.shingles, target.shingles) >= {MIN_CONTAINMENT_SHINGLES})
), qualified as (
    select s.*, b.jurisdiction_id = %s as home
      from scores s join core.bills b on b.id = s.bill_id
     where s.same >= {MIN_SAME} or s.containment >= {MIN_CONTAINMENT}
), ranked as (
    select q.*,
           row_number() over (partition by home order by greatest(same::float8 / {SIGNATURE_SIZE},
                   case when not home then containment / 2 end) desc,
                   same desc, bill_id) as group_rank,
           row_number() over (order by greatest(same::float8 / {SIGNATURE_SIZE},
                   case when not home then containment / 2 end) desc,
                   same desc, bill_id) as overall_rank
      from qualified q
     where same >= {MIN_SAME} or not home
)
"""

CANDIDATES = f"""{_RANKED}
select bill_id, version_id, same, home from ranked
 where group_rank <= {TOP} or overall_rank <= {MAX_NOTIFY}
 order by greatest(same::float8 / {SIGNATURE_SIZE},
                   case when not home then containment / 2 end) desc,
          same desc, bill_id
"""

# A recheck compares the stored signature again and keeps the best TOP of each group. The database
# compares them with the stored rows and writes only the difference, so nothing but two counts is
# sent back (K-1132): before, each of about 125,000 rechecks a day sent its candidates and its
# stored rows here to be compared.
REFRESH = f"""{_RANKED}, want as (
    select r.bill_id as other, r.home, r.group_rank as rank,
           (r.same::float8 / {SIGNATURE_SIZE})::real as similarity, r.version_id
      from ranked r where r.group_rank <= {TOP}
), gone as (
    delete from core.related_bills h
     where h.bill_id = %s and h.related_bill_id <> all (array(select other from want))
    returning 1
), put as (
    insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank,
           similarity, version_id, related_version_id, method)
    select %s::uuid, w.other, w.home, w.rank, w.similarity, %s::uuid, w.version_id, %s
      from want w
     where not exists (
           select from core.related_bills h
            where h.bill_id = %s and h.related_bill_id = w.other
              and (h.same_jurisdiction, h.rank, h.similarity, h.version_id,
                   h.related_version_id, h.method)
                = (w.home, w.rank, w.similarity, %s::uuid, w.version_id, %s))
     order by w.other
    on conflict (bill_id, related_bill_id) do update set
           same_jurisdiction = excluded.same_jurisdiction, rank = excluded.rank,
           similarity = excluded.similarity, version_id = excluded.version_id,
           related_version_id = excluded.related_version_id, method = excluded.method,
           computed_at = now()
    returning 1
)
select (select count(*) from gone)::int, (select count(*) from put)::int
"""


def matches(
    cur: Any, bill_id: str, sig: Sequence[int], jurisdiction: str
) -> list[tuple[str, str, bool, float]]:
    """Best first. Store Jaccard even when containment promoted the pair.

    Only the rows `related_bills` reads come back (K-1050): the first TOP of each group and the
    first MAX_NOTIFY overall, in the full list's order. The order is total (bill_id breaks every
    tie), so each kept row has the same place relative to the others as in the full list."""
    cur.execute(
        CANDIDATES,
        (list(sig), bands(sig), bill_id, MINHASH_VERSION, MAX_CANDIDATES, bill_id, jurisdiction),
    )
    return [
        (str(other), str(version), bool(home), int(same) / SIGNATURE_SIZE)
        for other, version, same, home in cur.fetchall()
    ]


def refresh(cur: Any, bill_id: str, version_id: str, sig: Sequence[int], jurisdiction: str) -> int:
    """Store the bill's best matches again and return how many rows changed. It writes what
    `related_bills` writes from `matches`, without sending either list here."""
    if not sig:
        cur.execute("delete from core.related_bills where bill_id = %s", (bill_id,))
        return max(int(cur.rowcount), 0)
    read = (list(sig), bands(sig), bill_id, MINHASH_VERSION, MAX_CANDIDATES, bill_id, jurisdiction)
    row = (bill_id, bill_id, version_id, MINHASH_VERSION, bill_id, version_id, MINHASH_VERSION)
    cur.execute(REFRESH, (*read, *row))
    gone, put = cur.fetchone()
    return int(gone) + int(put)


def _signature_for(
    cur: Any, store: _Reader, bill_id: str, version_id: str, key: str
) -> tuple[list[int], bool]:
    """The bill's stored signature, or a new one from the text (written to core.bill_minhash).
    The flag says whether it is new. Empty signatures have no bands."""
    cur.execute(
        "select version_id, minhash_version, signature from core.bill_minhash where bill_id = %s",
        (bill_id,),
    )
    row = cur.fetchone()
    if row is not None and str(row[0]) == version_id and row[1] == MINHASH_VERSION:
        return list(row[2]), False
    hashes = shingles(store.get(key).decode("utf-8"))
    # A formula-only text has one empty document marker and no searchable bands.
    # Mark it current so a limited backfill cannot keep selecting it forever.
    sig = signature(hashes) if hashes else []
    cur.execute(
        "insert into core.bill_minhash"
        " (bill_id, version_id, minhash_version, shingles, signature, bands)"
        " values (%s, %s, %s, %s, %s::integer[], %s::bigint[])"
        " on conflict (bill_id) do update set version_id = excluded.version_id,"
        " minhash_version = excluded.minhash_version, shingles = excluded.shingles,"
        " signature = excluded.signature, bands = excluded.bands, created_at = now()",
        (bill_id, version_id, MINHASH_VERSION, len(hashes) or 1, sig, bands(sig) if sig else []),
    )
    return sig, True


def related_bills(conn: Any, store: _Reader, bill_id: str, notify: bool = True) -> int:
    """Refresh one bill's related list and the prior_session rows its matches imply.

    Returns how many rows changed (written or removed).
    """
    cur = conn.cursor()
    cur.execute(
        "select v.id, v.text_object_key, b.jurisdiction_id from core.bill_versions v"
        " join core.bills b on b.id = v.bill_id"
        " where v.bill_id = %s and v.text_object_key is not null and v.removed_at is null"
        " order by v.ordinal desc, v.version_date desc nulls last limit 1",
        (bill_id,),
    )
    row = cur.fetchone()
    if row is None:
        conn.commit()
        return 0
    version_id, key, jurisdiction = str(row[0]), row[1], row[2]
    sig, new = _signature_for(cur, store, bill_id, version_id, key)
    if notify and not new:
        # The bill's own job, and its signature is the stored one: a new signature elsewhere
        # queues a recheck (notify off), so nothing this job would compare has changed.
        conn.commit()
        return 0
    if not new:
        changed = refresh(cur, bill_id, version_id, sig, jurisdiction)
        if changed:  # the prior-session rows follow from the stored matches
            changed += prior_session.derive(cur, bill_id)
        conn.commit()
        return changed
    # Connections also reads incoming links. Drop obsolete ones by the reverse index.
    cur.execute(
        "delete from core.related_bills where (bill_id, related_bill_id) in ("
        " select bill_id, related_bill_id from core.related_bills"
        " where (bill_id = %s or related_bill_id = %s) and method <> %s"
        " order by bill_id, related_bill_id for update)",
        (bill_id, bill_id, MINHASH_VERSION),
    )
    changed = int(cur.rowcount)
    found_matches = matches(cur, bill_id, sig, jurisdiction) if sig else []
    want: dict[str, tuple[bool, int, float, str]] = {}
    for group in (True, False):
        for rank, (other, other_version, _, score) in enumerate(
            [m for m in found_matches if m[2] is group][:TOP], start=1
        ):
            want[other] = (group, rank, score, other_version)

    cur.execute(
        "select related_bill_id, same_jurisdiction, rank, similarity, version_id,"
        " related_version_id, method from core.related_bills where bill_id = %s",
        (bill_id,),
    )
    have = {str(r[0]): r for r in cur.fetchall()}
    for other in sorted(set(have) - set(want)):  # in one order, so two jobs never deadlock
        cur.execute(
            "delete from core.related_bills where bill_id = %s and related_bill_id = %s",
            (bill_id, other),
        )
        changed += 1
    for other, (same, rank, score, other_version) in want.items():
        old = have.get(other)
        if (
            old is not None
            and old[1] == same
            and old[2] == rank
            and abs(float(old[3]) - score) < 1e-6
            and str(old[4]) == version_id
            and str(old[5]) == other_version
            and old[6] == MINHASH_VERSION
        ):
            continue
        cur.execute(
            "insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank,"
            " similarity, version_id, related_version_id, method)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (bill_id, related_bill_id) do update set"
            " same_jurisdiction = excluded.same_jurisdiction, rank = excluded.rank,"
            " similarity = excluded.similarity, version_id = excluded.version_id,"
            " related_version_id = excluded.related_version_id, method = excluded.method,"
            " computed_at = now()",
            (bill_id, other, same, rank, score, version_id, other_version, MINHASH_VERSION),
        )
        changed += 1
    changed += prior_session.derive(cur, bill_id)
    if notify and found_matches:
        # Recheck both groups' winners even when the first 50 scores are all domestic.
        targets = dict.fromkeys([*want, *(m[0] for m in found_matches[:MAX_NOTIFY])])
        queue_related_many(cur, list(targets)[:MAX_NOTIFY], notify=False)
    conn.commit()
    return changed
