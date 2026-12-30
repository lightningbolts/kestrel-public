"""Word-level diff between two versions of a bill (spec sections 6 and 16).

1. Both texts split into tokens: words, single punctuation marks, and runs of whitespace.
   Whitespace tokens compare equal to each other, so a reflowed line is not a change.
2. The texts are first matched paragraph by paragraph with `difflib` (standard library), which
   anchors long unchanged stretches. Inside each changed stretch, tokens are matched by longest
   common subsequence when the stretch is small (sections are short), in place of
   diff-match-patch (decision 0010), and by `difflib` above that size while few of its tokens
   repeat. A stretch whose tokens repeat too often for `difflib` is split at anchors, the words
   found once in each side, in order (a patience diff), or runs of a few words when every word
   repeats, and each piece between anchors is matched the same way. A piece with no anchor, or
   any piece after the diff has spent its work budget, stays one change (decision 0286).
   `difflib` on such a stretch's tokens took hours on a reprinted 1,167-page bill.
3. Runs merge: whitespace between two changes joins them into one change, so "10 employees
   until 2030" becomes one strike and one insert, not four.
4. Each change is a pair (deleted text, inserted text) at a character offset in each text.

The worker stores the result as hunks, each with a little unchanged context, so the bill page
renders a diff without computing one (AGENTS.md rules 24 and 25).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Literal

DIFF_VERSION = "k12-v2"  # bump when the output changes, so stored diffs are recomputed

_TOKEN = re.compile(r"\w+|[^\w\s]|\s+")
_LCS_MAX_CELLS = 250_000
# The longest-common-subsequence cells one diff may fill in all (about a minute of work); past
# this, a changed piece too large for its own table stays one change (decision 0286).
WORK_BUDGET_CELLS = 40_000_000
# Pairs of equal paragraphs, or of equal tokens in a changed stretch, above which `difflib` is
# not used: each of its match searches visits every such pair, so its time grows as their square.
_PARA_MATCH_MAX = 2_000_000
CONTEXT_WORDS = 12

Op = Literal["=", "-", "+"]


@dataclass(frozen=True)
class Segment:
    op: Op
    old: str  # text in the old version ('' for an insert)
    new: str  # text in the new version ('' for a delete)


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(text)


def _key(tok: str) -> str:
    return " " if tok.isspace() else tok


def _lcs(a: list[str], b: list[str]) -> list[tuple[int, int, int]]:
    """Matching blocks (i, j, size) of a longest common subsequence, by the O(n*m) table."""
    n, m = len(a), len(b)
    table = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        row, below = table[i], table[i + 1]
        ai = a[i]
        for j in range(m - 1, -1, -1):
            row[j] = below[j + 1] + 1 if ai == b[j] else max(below[j], row[j + 1])
    blocks: list[tuple[int, int, int]] = []
    i = j = 0
    while i < n and j < m:
        if a[i] == b[j]:
            if blocks and blocks[-1][0] + blocks[-1][2] == i and blocks[-1][1] + blocks[-1][2] == j:
                bi, bj, size = blocks[-1]
                blocks[-1] = (bi, bj, size + 1)
            else:
                blocks.append((i, j, 1))
            i += 1
            j += 1
        elif table[i + 1][j] >= table[i][j + 1]:
            i += 1
        else:
            j += 1
    return blocks


@dataclass
class Budget:
    """The work one diff may do, and how many changed pieces it left whole (coarse)."""

    cells: int = WORK_BUDGET_CELLS
    coarse: int = 0


# Anchor lengths in tokens, tried in turn: a word found once on each side, then a run of three
# words (five tokens with their spaces), then of six, for a long text whose every word repeats.
_ANCHOR_SIZES = (1, 5, 11)


def _unique_anchors(
    a: list[str], b: list[str], i0: int, i1: int, j0: int, j1: int, k: int
) -> list[tuple[int, int]]:
    """(i, j) of the runs of `k` tokens found exactly once in a[i0:i1] and once in b[j0:j1],
    keeping the longest chain in order on both sides (patience sorting), none overlapping."""

    def key(seq: list[str], x: int) -> Any:
        return seq[x] if k == 1 else tuple(seq[x : x + k])

    count_a: dict[Any, int] = {}
    for i in range(i0, i1 - k + 1):
        t = key(a, i)
        count_a[t] = count_a.get(t, 0) + 1
    count_b: dict[Any, int] = {}
    pos_b: dict[Any, int] = {}
    for j in range(j0, j1 - k + 1):
        t = key(b, j)
        if count_a.get(t) == 1:
            count_b[t] = count_b.get(t, 0) + 1
            pos_b[t] = j
    pairs = []
    for i in range(i0, i1 - k + 1):
        t = key(a, i)
        if count_b.get(t) == 1 and count_a.get(t) == 1:
            pairs.append((i, pos_b[t]))
    if not pairs:
        return []
    # Longest increasing chain of j, in O(n log n).
    tails: list[int] = []  # tails[n]: index into pairs of the smallest tail of a chain of n+1
    prev = [-1] * len(pairs)
    for n, (_i, j) in enumerate(pairs):
        lo, hi = 0, len(tails)
        while lo < hi:
            mid = (lo + hi) // 2
            if pairs[tails[mid]][1] < j:
                lo = mid + 1
            else:
                hi = mid
        if lo > 0:
            prev[n] = tails[lo - 1]
        if lo == len(tails):
            tails.append(n)
        else:
            tails[lo] = n
    chain: list[tuple[int, int]] = []
    n = tails[-1]
    while n != -1:
        chain.append(pairs[n])
        n = prev[n]
    chain.reverse()
    out: list[tuple[int, int]] = []
    for i, j in chain:
        if not out or (i >= out[-1][0] + k and j >= out[-1][1] + k):
            out.append((i, j))
    return out


def _anchored_blocks(a: list[str], b: list[str], budget: Budget) -> list[tuple[int, int, int]]:
    """Matching blocks of a large stretch: common ends, then pieces between unique anchors,
    each matched by the table when small enough and split again when not."""
    matches: list[tuple[int, int]] = []  # single matched (i, j) pairs, merged at the end
    stack = [(0, len(a), 0, len(b))]
    while stack:
        i0, i1, j0, j1 = stack.pop()
        while i0 < i1 and j0 < j1 and a[i0] == b[j0]:
            matches.append((i0, j0))
            i0, j0 = i0 + 1, j0 + 1
        while i0 < i1 and j0 < j1 and a[i1 - 1] == b[j1 - 1]:
            i1, j1 = i1 - 1, j1 - 1
            matches.append((i1, j1))
        cells = (i1 - i0) * (j1 - j0)
        if cells == 0:
            continue
        if cells <= _LCS_MAX_CELLS:
            if cells > budget.cells:
                budget.coarse += 1  # the budget is spent: one change
                continue
            budget.cells -= cells
            for bi, bj, size in _lcs(a[i0:i1], b[j0:j1]):
                matches.extend((i0 + bi + x, j0 + bj + x) for x in range(size))
            continue
        # Finding anchors scans the piece, so each try is charged its length: a piece split one
        # token at a time cannot turn quadratic.
        anchors: list[tuple[int, int]] = []
        k = 1
        for k in _ANCHOR_SIZES:
            cost = k * ((i1 - i0) + (j1 - j0))
            if cost > budget.cells:
                break
            budget.cells -= cost
            anchors = _unique_anchors(a, b, i0, i1, j0, j1, k)
            if anchors:
                break
        if not anchors:
            budget.coarse += 1  # no anchor, or the budget is spent: one change
            continue
        pi, pj = i0, j0
        for ai, aj in anchors:
            matches.extend((ai + x, aj + x) for x in range(k))
            stack.append((pi, ai, pj, aj))
            pi, pj = ai + k, aj + k
        stack.append((pi, i1, pj, j1))
    matches.sort()
    blocks: list[tuple[int, int, int]] = []
    for i, j in matches:
        if blocks and blocks[-1][0] + blocks[-1][2] == i and blocks[-1][1] + blocks[-1][2] == j:
            bi, bj, size = blocks[-1]
            blocks[-1] = (bi, bj, size + 1)
        else:
            blocks.append((i, j, 1))
    return blocks


def _equal_pairs(a: Sequence[str], b: Sequence[str]) -> int:
    """Pairs of equal items across the two sides: the work of one `difflib` match search."""
    count_b = Counter(b)
    return sum(n * count_b.get(x, 0) for x, n in Counter(a).items())


class _OverBudget(Exception):
    pass


class _BoundedMatcher(SequenceMatcher[str]):
    """`difflib`'s matcher, charged for every match search it runs: a search visits, for each
    item of its first range, every position of an equal item in the second side. Past `limit`
    (or the diff's budget) it stops with `_OverBudget`."""

    def __init__(self, a: Sequence[str], b: Sequence[str], budget: Budget, limit: int) -> None:
        self.budget = budget
        self.left = min(limit, budget.cells)
        self.seq_a, self.seq_b = a, b
        super().__init__(None, a, b, autojunk=False)
        # Each item of `b` to its positions, built by `difflib` (typeshed leaves it out).
        self.positions: dict[str, list[int]] = self.__dict__["b2j"]

    def find_longest_match(
        self, alo: int = 0, ahi: int | None = None, blo: int = 0, bhi: int | None = None
    ) -> Any:
        ahi = len(self.seq_a) if ahi is None else ahi
        bhi = len(self.seq_b) if bhi is None else bhi
        b2j, a = self.positions, self.seq_a
        cost = (ahi - alo) + sum(len(b2j.get(a[i], ())) for i in range(alo, ahi))
        if cost > self.left:
            raise _OverBudget
        self.left -= cost
        self.budget.cells -= cost
        return super().find_longest_match(alo, ahi, blo, bhi)


# The most one `difflib` run may spend of a diff's budget before the anchors take over, about a
# second. HB 1128's Original to Second Substitute spends 18.6 million in half a second.
_MATCHER_LIMIT = 30_000_000


def _matcher_blocks(
    a: Sequence[str], b: Sequence[str], budget: Budget
) -> list[tuple[int, int, int]] | None:
    """`difflib`'s matching blocks when few items repeat and its searches fit the budget, else
    None. Every diff `difflib` finished before K-200 fits, so it gives the same output."""
    if _equal_pairs(a, b) > _PARA_MATCH_MAX:
        return None
    try:
        sm = _BoundedMatcher(a, b, budget, _MATCHER_LIMIT)
        return [(m.a, m.b, m.size) for m in sm.get_matching_blocks() if m.size]
    except _OverBudget:
        return None


def _token_blocks(a: list[str], b: list[str], budget: Budget) -> list[tuple[int, int, int]]:
    ka, kb = [_key(t) for t in a], [_key(t) for t in b]
    cells = len(ka) * len(kb)
    if cells <= _LCS_MAX_CELLS:
        if cells <= budget.cells:
            budget.cells -= cells
            return _lcs(ka, kb)
        # The budget is spent: the anchors still match the common ends, then stop.
        return _anchored_blocks(ka, kb, budget)
    blocks = _matcher_blocks(ka, kb, budget)
    return blocks if blocks is not None else _anchored_blocks(ka, kb, budget)


def _para_opcodes(
    a: list[str], b: list[str], budget: Budget
) -> Sequence[tuple[str, int, int, int, int]]:
    """Paragraph opcodes ('equal' or 'replace', a range, b range). `difflib` compares each
    paragraph of one side with every equal paragraph of the other, so a text with thousands of
    blank or repeated lines takes it quadratic time: past `_PARA_MATCH_MAX` such pairs the
    paragraphs are matched by anchors instead, as tokens are (decision 0286)."""
    blocks = _matcher_blocks(a, b, budget)
    if blocks is None:
        blocks = _anchored_blocks(a, b, budget)
    out: list[tuple[str, int, int, int, int]] = []
    i = j = 0
    for bi, bj, size in [*blocks, (len(a), len(b), 0)]:
        if i < bi or j < bj:
            out.append(("replace", i, bi, j, bj))
        if size:
            out.append(("equal", bi, bi + size, bj, bj + size))
        i, j = bi + size, bj + size
    return out


def _raw_segments(old: str, new: str, budget: Budget) -> list[tuple[str, str, str]]:
    """Unmerged (kind, old text, new text) runs, kind '=' or 'c' (changed), in order, covering
    both texts exactly."""
    a_paras = old.split("\n")
    b_paras = new.split("\n")
    a_tok: list[str] = []
    b_tok: list[str] = []
    a_para_start: list[int] = []
    b_para_start: list[int] = []
    for paras, toks, starts in ((a_paras, a_tok, a_para_start), (b_paras, b_tok, b_para_start)):
        for k, p in enumerate(paras):
            starts.append(len(toks))
            toks.extend(tokens(p))
            if k < len(paras) - 1:
                toks.append("\n")
        starts.append(len(toks))

    out: list[tuple[str, str, str]] = []

    def emit_changed(i0: int, i1: int, j0: int, j1: int) -> None:
        a, b = a_tok[i0:i1], b_tok[j0:j1]
        i = j = 0
        for bi, bj, size in [*_token_blocks(a, b, budget), (len(a), len(b), 0)]:
            if i < bi or j < bj:
                out.append(("c", "".join(a[i:bi]), "".join(b[j:bj])))
            if size:
                out.append(("=", "".join(a[bi : bi + size]), "".join(b[bj : bj + size])))
            i, j = bi + size, bj + size

    for tag, p0, p1, q0, q1 in _para_opcodes(a_paras, b_paras, budget):
        i0, i1 = a_para_start[p0], a_para_start[p1]
        j0, j1 = b_para_start[q0], b_para_start[q1]
        if tag == "equal":
            out.append(("=", "".join(a_tok[i0:i1]), "".join(b_tok[j0:j1])))
        else:
            emit_changed(i0, i1, j0, j1)
    return out


def diff(old: str, new: str, budget: Budget | None = None) -> list[Segment]:
    """Merged segments: '=' (same in both), '-' (deleted), '+' (inserted). A replacement is a
    '-' followed by a '+'. Concatenating `old` of every segment gives the old text, and `new`
    gives the new text. `budget` bounds the work and counts the pieces left whole."""
    merged: list[list[str]] = []  # [kind, old, new], kind '=' or 'c' (change)
    for kind, o, n in _raw_segments(old, new, budget or Budget()):
        if not o and not n:
            continue
        if not o.strip() and not n.strip():
            kind = "="  # spacing alone is not a change
        if merged and merged[-1][0] == kind:
            merged[-1][1] += o
            merged[-1][2] += n
        else:
            merged.append([kind, o, n])
    # Whitespace alone between two changes joins them (step 3).
    k = 1
    while k < len(merged) - 1:
        prev, mid, nxt = merged[k - 1], merged[k], merged[k + 1]
        if mid[0] == "=" and prev[0] == "c" and nxt[0] == "c" and not mid[1].strip():
            prev[1] += mid[1] + nxt[1]
            prev[2] += mid[2] + nxt[2]
            del merged[k : k + 2]
        else:
            k += 1
    out: list[Segment] = []
    for kind, o, n in merged:
        if kind == "=":
            out.append(Segment("=", o, n))
            continue
        if o:
            out.append(Segment("-", o, ""))
        if n:
            out.append(Segment("+", "", n))
    return out


def _words(text: str) -> int:
    return len(re.findall(r"\w+", text))


def _head_words(text: str, n: int) -> str:
    """The first `n` words of `text` with the space after them, or all of `text` when it has no
    more than `n` words (so a word that ends the document is kept)."""
    words = list(re.finditer(r"\S+", text))
    return text if len(words) <= n else text[: words[n].start()]


def _tail_words(text: str, n: int) -> str:
    """The last `n` words of `text` with the space before them, or all of `text` when it has no
    more than `n` words (so a word that starts the document is kept)."""
    words = list(re.finditer(r"\S+", text))
    return text if len(words) <= n else text[words[-n - 1].end() :]


def hunks(segments: list[Segment], context: int = CONTEXT_WORDS) -> list[dict[str, Any]]:
    """Group changes with `context` words of unchanged text on each side. Each hunk holds its
    character offsets in both texts and its segments as [op, text] pairs; '=' text is the new
    version's."""
    out: list[dict[str, Any]] = []
    old_pos = new_pos = 0
    current: dict[str, Any] | None = None
    for idx, seg in enumerate(segments):
        if seg.op == "=":
            is_last = idx == len(segments) - 1
            if current is not None:
                lead = _head_words(seg.new, context)
                long_gap = _words(seg.new) > 2 * context or is_last
                if long_gap:
                    if lead:
                        current["segments"].append(["=", lead])
                    out.append(current)
                    current = None
                else:
                    current["segments"].append(["=", seg.new])
            old_pos += len(seg.old)
            new_pos += len(seg.new)
            continue
        if current is None:
            prev = segments[idx - 1] if idx > 0 and segments[idx - 1].op == "=" else None
            tail = _tail_words(prev.new, context) if prev else ""
            current = {
                "old_offset": old_pos - (len(_tail_words(prev.old, context)) if prev else 0),
                "new_offset": new_pos - len(tail),
                "change_old_offset": old_pos,
                "change_new_offset": new_pos,
                "segments": [["=", tail]] if tail else [],
            }
        current["segments"].append([seg.op, seg.old or seg.new])
        old_pos += len(seg.old)
        new_pos += len(seg.new)
    if current is not None:
        out.append(current)
    return out


def word_counts(segments: list[Segment]) -> tuple[int, int]:
    """(words added, words removed)."""
    added = sum(_words(s.new) for s in segments if s.op == "+")
    removed = sum(_words(s.old) for s in segments if s.op == "-")
    return added, removed
