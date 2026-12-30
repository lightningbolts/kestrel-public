# 0763 Cross-state related bills

- Date: 2026-12-14
- Task: K-855
- Builds on decisions 0065 and 0687, technical spec section 9 (M3)

## Context

On December 14 production had 435,000 signatures and 305,000 bills with related rows.
About 200,000 signatures covered fewer than 300 shingles. The 1,212,944 same-jurisdiction
rows averaged 0.65 similarity. Only 3,600 bills had cross-jurisdiction matches, totaling
14,496 rows at a mean of 0.50. The median bill shared a band with four candidates and the
maximum was about 2,900, below the 5,000 cap.

Uniform acts and compacts already matched across states. On short bills, a common enacting
clause could dominate the score. Massachusetts H 3285 (marine flora) and S 650 (broker notice)
showed 31% shared text. A state inserting a model act into a longer bill also diluted its
Jaccard overlap. At J = 0.25 the old 42 bands of three found about 49% of pairs.

## Decision

- Version `k855-minhash-v2` removes common enacting and amendment formulas, folds jurisdiction
  names from the state registry and Congress's country name, and replaces numbers and common
  statutory citations with a marker. Discard windows made entirely of structural words and
  markers. These fixed rules remove the shared Massachusetts template before hashing.
  A frequency table would require another pass over object storage, since the signatures
  cannot recover individual shingles. A changing stoplist would also leave signatures built
  against different vocabularies. Use these deterministic rules for this rebuild and revisit
  corpus frequencies if recurring local language still dominates.
- Keep 126 values and use 63 bands of two. The probability of a shared band is
  `1 - (1 - J²)^63`, about 98.3% at 0.25 and 99.97% at 0.35. In a small check on 33 recorded
  texts (plain_text, k251_text and extracted bill PDFs), both layouts on normalized text
  yielded 17 candidate pairs, median zero and maximum four candidates per text. This sample
  cannot predict the production tail. Check candidate counts during rollout.
- Keep J >= 0.25 for both groups. Also admit other jurisdictions with at least ten equal
  signature values and estimated containment of at least 0.65. Estimate containment as
  `min(1, J * (a + b) / ((1 + J) * min(a, b)))` for shingle counts a and b. The ten-value
  floor limits false positives when a large size ratio amplifies a few chance agreements.
  Rank other jurisdictions by the larger of J and half of containment, breaking ties by J
  then bill ID. This lets an embedded act outrank a moderate match while keeping J above
  0.50 ahead of every containment boost. Keep ten per group and give both groups' winners
  priority within the 50 reciprocal rechecks.
- Store J in `similarity` throughout. “% shared text” estimates the intersection divided by
  the union of normalized five-word shingle sets within the existing 200,000-character limit.
  Prior-session derivation still uses only same-jurisdiction J. Connections retains its 0.50
  floor, so a low-J containment match can appear only in Related bills.
- Keep the indexed band lookup capped at 5,000 rows before counting agreements in SQL.
  Read the target size once by primary key, join bills for potential matches and send only
  qualifying rows without signatures. An unchanged own job still skips the candidate read.
  A rebuild drops obsolete links in both directions using the bill and reverse indexes, then
  reconciles its list and derived prior sessions. A formula-only document gets one empty
  marker with empty signature and band arrays so it cannot match or block a limited backfill.

## Consequence

After deploying the new worker, run once in the configured ingest worker environment:

```sh
python -m kestrel_ingest.text.backfill --related
```

The command selects the newest active text per bill whose signature is missing or stale,
newest introductions first. It queues and commits 1,000 IDs per batch at priority 9. Open
jobs deduplicate. The existing text worker drains them at its usual pace. The job's notify
flag queues reciprocal comparisons only. No alert events or deliveries are written.
Use `--dry-run` to count outstanding signatures or `--limit 5000` for a staged run, letting
each batch drain before repeating. Lists can be sparse until both endpoints have been rebuilt.
Highly unequal lengths can still miss a band or fall below the evidence floor.
