# 0998: Distinguish unloaded state codes and increase broad-topic section budget

- **Date:** 2026-12-28
- **Task:** K-1230
- **Changes:** decisions 0940 and 0990 (`BLANK`, `asPolicyTopic`, `MAX_CHARS`, and `WORDS_RULE`).

## Context

Live `l14` comparisons showed two sources of confusion and missed answers on broad topics such as `energy`:

1. **Unloaded state codes labeled `"Not read yet"`:** Kestrel currently holds 42 of 51 state codes in `core.statutes`. The 9 states without a loaded code (`AR, GA, IN, MS, NH, OH, OK, TN, VT`) appeared under `"Not read yet 9"`, making it look like the comparison skipped them rather than that Kestrel does not yet hold their codes.
2. **Broad-topic truncation and statutory phrasing:** On broad topics with long statutory sections, `MAX_CHARS = 96_000` divided across up to 36 sections (with `FIRST_WEIGHT = 3` for the first 2 per question) left under 1,900 characters for later sections, and `WORDS_RULE` asked for statutory synonyms in `about` but not common statutory terms of art in `says`.

## Decision

1. **`unloaded: "Code not loaded"` in `BLANK`:** `asPolicyTopic()` marks states absent from `law.held` (when `law.held` is non-empty) in `Policy.unloaded`. `blankOf()` returns `"unloaded"` for those states and `"unread"` only for held states that have not been read yet, while `groups()` renders `"Code not loaded"` after `"Not read yet"`.
2. **Broad-topic recall budget & terms of art:** Raise `MAX_CHARS` from `96_000` to `120_000` (matching `CHECK_CHARS`) so each of the up to 36 sections keeps 25% more body text, and add a topic-neutral reminder in `WORDS_RULE` to include common statutory terms of art in `says`.
3. **Keep `LAW_VERSION` at `l14`:** Existing live `l14` comparisons stay valid and immediately render `"Code not loaded"` for unloaded states, while new comparisons benefit from the larger section budget and `says` guidance.

## Consequence

Readers immediately see why 9 states have no reading (`Code not loaded` vs `Not read yet`), existing comparisons stay intact with zero regressions, and broad-topic comparisons retain more statute text and statutory phrasing.
