# 0066: Bill topics are fixed word lists

## Context

StatePulse let readers filter bills by topic, such as education or housing. Kestrel's subject
filter only offers the subjects a source gives, and many sources give none: Washington, Arizona,
D.C., Arkansas, and Oregon have no subjects at all, and the rest use thousands of different
labels (California alone has about 7,900). A reader cannot pick "housing" across states from
that list.

## Decision

- `/bills` offers a Topic select with 22 fixed topics (`BILL_TOPICS` in
  `apps/web/lib/bill-filters.ts`). Each topic is a `to_tsquery` over the words that mark it, matched
  against `core.bills.search`, which already holds the title and the subjects (decision 0059) and
  has a GIN index.
- The topic is a closed value in the address (`?topic=housing`), so it joins the shared cache key
  and needs no database check.
- Words that the English stemmer folds into a common word need a second word. "Housing" and
  "House" both stem to `hous`, so the housing topic asks for "housing" with a word such as
  "affordable" or "shortage", or for a word only housing bills use (tenant, landlord, zoning).
- No migration and no normalizer change: the topic is read at query time.

## Consequence

- Topics work in every legislature, including those with no subjects, but they match words, not
  meaning. A bill can fall under a topic it only mentions, and a bill that never uses a topic's
  words is missed. A model-assigned topic (section 9) can replace the word lists later behind the
  same address.
- Changing a topic's words changes its results at once and needs no backfill.
