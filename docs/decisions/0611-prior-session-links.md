# 0611 Prior-session links from the related-bills matches

- Date: 2026-12-05
- Task: K-575

## Context

`core.bill_relations` already allows kind `prior_session` and the Open States mapping
(`openstates.source.RELATION_KINDS`) turns a `prior-session` relation into one, but no source
sends that relation: production holds 0 `prior_session` rows next to 11,414 companions and 68
`replaces`. A bill page therefore never says what a reintroduced bill was called last session.

The related-bills job (K-54, decision 0065) already stores the nearest bills by text in
`core.related_bills`: MinHash over 5-word shingles, up to 10 same-jurisdiction matches per bill.
Production holds about 295,000 same-jurisdiction pairs across two sessions, 105,000 of them at
similarity 0.8 or more and 115,000 with the exact same title. A reintroduced bill is the norm, so
this is the source to derive the links from, with no new fetch and no model.

## Decision

- **Where.** `services/ingest/src/kestrel_ingest/text/related.py` derives a bill's rows at the end
  of the same transaction that writes its `core.related_bills` matches. The normalizer stays the
  only writer of `core` (rule 2). The derivation lives in
  `kestrel_ingest.text.prior_session`, so the one-time backfill uses exactly the same code.
- **Candidates.** The bill's `core.related_bills` rows with `same_jurisdiction` true whose related
  bill's session started before the bill's session. The sessions' `start_date` values decide; when
  either is missing (or both are equal) the session identifiers decide. A session with no earlier
  ordering at all is not a candidate.
- **Thresholds.** Keep a candidate at `STRONG_SIMILARITY = 0.8` or more text similarity, or at
  `TITLE_SIMILARITY = 0.5` or more when the two bills' normalised titles match. A normalised title
  is lower case with punctuation collapsed to spaces and whitespace collapsed. Both constants
  are in `kestrel_ingest.text.prior_session`.
- **One per earlier session.** Sort a session's candidates by highest similarity, then the one
  whose title matches, then the lowest identifier, and keep the first. A bill links to at most one
  bill per earlier session, as "this was HB 1234 last session" asks.
- **Rows.** The kind is `prior_session` and the source is `related_bills`; `related_identifier` is
  the earlier bill's stored identifier. Only bill -> earlier bill is written, not the reverse; the
  web reads both directions. Each run deletes this source's rows the bill no longer wants and
  inserts the wanted ones with `on conflict do nothing`, so a rerun with no change writes nothing
  (rule 4). The delete and insert are filtered by `source = 'related_bills'`, so an Open States
  `prior_session` row is never updated or deleted.
- **Backfill.** `python -m kestrel_ingest.text.prior_session` derives the rows for every bill that
  already has `core.related_bills` rows, in keyset batches of 2,000 bills. It writes no events and
  no deliveries (rule 5) and prints how many rows changed. A second run writes nothing.
- **Carry-over merges.** `merge_carryover` already moves `core.bill_relations` rows and drops a
  duplicate before it would break the `(bill_id, related_bill_id, kind)` key, for both the bill
  and the related bill. The new rows therefore need no merge code; a test proves both directions
  still settle on one row.

## Consequence

- A bill with a strong text match or an identical title in an earlier session gets one
  `prior_session` row per earlier session, which the bill page can show as "last session".
- Changing a threshold means running the backfill again; nothing is recomputed by a schema change.
- The links follow the related-bills list, so a bill with no stored text still gets none. The next
  `related_bills` run for either bill writes its rows.
- A merge never adds a second row for one bill, related bill, and kind; the carried-over copy's
  row either moves or is dropped because the kept bill already holds it.

## Index

`core.bill_relations` had no index on `related_bill_id`, and the bill connections graph (K-576)
reads relations in both directions. Migration `k575_relations_related` adds
`bill_relations_related`, so the reverse lookup stays an index read as prior_session rows grow.
