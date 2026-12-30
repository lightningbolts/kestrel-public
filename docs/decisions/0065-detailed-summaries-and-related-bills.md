# 0065 Detailed summaries and related bills, before the pilot

- Date: 2026-11-22
- Task: K-54

## Context

Spec section 9 holds ML and prediction until after the pilot. On 2026-11-22 the owner compared
Kestrel with StatePulse and chose to bring the AI features forward in three steps: (1) show the
plain summaries the text worker already writes (K-53, decision 0064), (2) detailed summaries of each
bill version and a "Related bills" list (this task), and (3) prediction and AI-written letters
later. **The owner chose to bring step 2 forward, before the pilot.** This decision overrides spec
section 9's status line for these two features only. Prediction (M1, M2), topic spikes (M4), and
AI letters stay held back until after the pilot, as the spec says.

Decision 0010 sets how the plain summaries are made: a worker job in `ingest.jobs`, run by the
normalizer, calls Gemini's `generateContent` endpoint over plain HTTPS with `SUMMARY_MODEL_API_KEY`
(model `SUMMARY_MODEL`, default `gemini-3.5-flash-lite`), reads at most 32,000 characters of text,
and caches each answer by version and prompt version, so a rerun asks the model nothing. No web
route triggers model work. The 50-state Open States load is still running, so a large amount of
new bill text arrives over the next week.

## Decision

1. **Detailed summary.** A new job kind, `summarize_detail`, writes one structured summary per bill
   version with text into a new table, `core.detailed_summaries`, keyed by version and prompt
   version (`k54-v1`). The body is JSON with fixed keys: `overview` (2 to 4 sentences), `changes`
   (what the version changes in law), `affected` (who it affects), `money` (amounts, fees,
   appropriations, penalties), `dates` (effective dates, deadlines, expirations), and `sections`
   (each changed section with its citation, when the text gives one, and what it does). The model
   is asked for JSON against a response schema; the job checks the answer and keeps only those
   keys, at most 12 items per list and 600 characters per item. An answer that does not parse
   fails the attempt, which retries with backoff (`ingest.jobs`) and goes dead after its last.
   - **Same model setup as the plain summaries:** the same `GeminiModel`, key, model id, and
     endpoint, from the worker only. No new provider and no new key.
   - **Only versions with text.** `fetch_text` queues the job when it stores a version's text, in
     the same transaction as the plain summary job; a version with no text makes the job dead at
     once. The model reads at most 48,000 characters (about 12,000 tokens). The row records how
     many characters the model read and how long the text is, and the page says when the summary
     covers only the first part.
   - **Budget and cap.** The worker runs `summarize_detail` jobs in a pass of their own after the
     other text jobs, and only when the model key is set. `DETAIL_SUMMARY_DAILY_LIMIT` (default
     400) caps the rows written in any rolling 24 hours, and `DETAIL_SUMMARY_RUN_LIMIT` (default
     25) caps the jobs one worker invocation runs. Past either limit the jobs wait in the queue;
     nothing is dropped. At about 12,000 input tokens and 1,500 output tokens a summary, 400 a day
     stays well under a dollar a day at Flash-Lite prices. Jobs run at priority 7, after text
     fetches and plain summaries (5), so the budget never holds up the text.
   - **The schema.** The job connects as `kestrel_normalizer`, so the table is in `core`, next to
     `core.summaries` and `core.bill_version_diffs`, which the same worker writes (rule 2). The
     web role reads it.
2. **Related bills.** A new job kind, `related_bills`, writes up to 10 bills in the same
   jurisdiction and up to 10 in other jurisdictions for each bill with text, ranked by text
   similarity, into `core.related_bills`. **No embeddings.** Embeddings would need an embedding
   model, which is either a new API (a keyed source) or a model served on our own worker, and
   neither is in place. pg_trgm and tsvector would need the text in Postgres, but the text lives
   in the object store (decision 0050). So the job uses the second pass of spec section 9's M3
   plan on its own: MinHash on 5-word shingles, with locality-sensitive hashing to find candidates.
   - The job reads the bill's newest version with text, lower-cases it, splits it into words
     (letters and digits), and hashes each 5-word shingle. 126 hash functions give the signature
     (`core.bill_minhash`, one row per bill, int4 values), and 42 bands of 3 values give band keys,
     indexed with GIN. Bills that share a band key are candidates (at most 5,000), and the share of
     equal signature values estimates the Jaccard overlap J of the two shingle sets. A pair is
     listed at J of at least 0.25; spec section 9 calls J of 0.30 or more shared language. With
     42 bands of 3, a pair at J = 0.5 is found 99.6 percent of the time, at 0.4 93 percent, and at
     0.3 68 percent.
   - Text past the first 200,000 characters is left out of the signature, so a 1,000-page budget
     bill does not hold the worker for minutes.
   - The list is symmetric in practice: when a bill gets a new signature (its first text, or a
     newer version), the job queues `related_bills` for every bill it lists, so they list it
     back. Those follow-up jobs queue nothing more.
   - Jobs run at priority 6 and need no model and no budget. The job writes only rows that
     change, so a rerun with the same text writes nothing.
   - This is not M3. It has no embeddings, no hand-labeled precision score, and no model row, so it
     writes `core.related_bills`, not `ml.bill_similarity`, and the page calls it "similar text",
     not "model legislation". When M3 is built after the pilot it can replace this list.
3. **Backfill.** `python -m kestrel_ingest.text.backfill --detail` queues `summarize_detail` for
   the newest version with text of each bill that has no detailed summary, and `--related` queues
   `related_bills` for each bill with text and no signature, both at priority 9, newest first. The
   daily limit paces the detail backfill. Neither writes events or deliveries (rule 5).
4. **The web.** The bill page shows a "Detailed summary" box for the newest version that has one,
   folded under `More` after its overview, and a "Related bills" box in the aside, grouped by "In
   <state>" and "Other legislatures" (Congress is one of them). Both say they are machine-written, name what they describe, and
   carry their as-of time and source. With no row, neither box is drawn. Both are plain reads of
   precomputed rows through the shared bill cache (rule 25). No route asks the model for anything,
   so rule 18 has nothing to limit.
5. **Migration.** Alembic `0011` creates the three tables. Their foreign keys take a share row
   exclusive lock on `core.bills` and `core.bill_versions`, which the ingest jobs write, so the
   migration sets `lock_timeout = '15min'` and `statement_timeout = '20min'` (decision 0063).

## Consequence

- Changing the detail prompt means bumping `DETAIL_PROMPT_VERSION`; old rows stay as history, and
  the page shows the newest prompt version's row.
- Changing the shingle size, hash seeds, or band layout means bumping `MINHASH_VERSION`, which
  makes every stored signature stale; the job recomputes a bill's signature when its version does
  not match, and a `--related` backfill queues them all.
- A bill that drops out of another bill's list (because that bill's text changed) stays there
  until the other bill is computed again. Small and harmless; the next text of either bill fixes it.
- Bills without stored text (most Open States states, until their text is read) get neither box.
- Storage: about 1 KB of signature and band keys per bill, so 500,000 bills is about 500 MB with
  the index. Revisit before a full 50-state text load if the database nears its plan limit.
