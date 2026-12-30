# 0069 Compare bills across legislatures, and where a policy spread

- Date: 2026-11-22
- Task: K-58

## Context

On 2026-11-22 the owner asked to close the StatePulse features Kestrel still lacks. One is a
cross-state comparison: a reader picks bills from different legislatures and sees them side by
side, with a short machine-written account of how they differ, and sees where a policy spread
from state to state. K-54 (decision 0065) already stores a detailed summary of each bill version
(`core.detailed_summaries`) and up to ten bills in other legislatures with overlapping text
(`core.related_bills`, MinHash, no embeddings). Rule 24 keeps model work in worker jobs, rule 18
requires a signed-in user and a per-user daily limit on any route that causes model work, and rule
25 keeps heavy queries off page loads.

### What StatePulse attempted and left undone

StatePulse's "Compare States" page (`src/app/(main)/summaries/page.tsx`,
`StateLegislationComparison.tsx`, `StructuredComparison.tsx`, and
`src/app/api/legislation/compare/{route,coverage/route,synthesize/route}.ts`) shipped as "Beta"
and "Experimental, results can be slow and may not be accurate yet". From the code:

1. **It started from a search query, not a bill.** A reader typed an issue; the service picked
   "each state's most relevant bill" by keyword or embedding rank. There was no way to start from
   a bill page, choose the bills, or add and remove one.
2. **It depended on embeddings it did not have.** A coverage route reported how many bills had
   embeddings, and ranking fell back to keywords when coverage was low. The embeddings came from a
   keyed model API, which Kestrel may not use at run time (rule 1).
3. **The model ran in the web request.** `synthesize/route.ts` called the model inside a POST
   handler, so every click paid for a generation, and a slow model held the request.
4. **No sign-in, an IP rate limit only.** The synthesize and compare routes keyed their limits on
   `x-forwarded-for`, which a client sets, and kept them in process memory, so limits reset per
   instance. No per-user daily cap existed.
5. **Nothing was stored.** The synthesis went back to the browser and was lost; the next reader
   paid again. The page did not say which model wrote it or when.
6. **No side by side.** `StructuredComparison` grouped short excerpts of each bill's one summary
   under topic labels; it did not line up stage, sponsors, dates, or what each section of each
   bill does. It cited no source or as-of time.
7. **No spread.** Nothing showed which state moved first or the order in which the policy appeared
   elsewhere.
8. **It needed scripts.** The whole feature was a client component driven by `fetch` calls.

## Decision

1. **The comparison page** is `/compare?bills=<id>,<id>,...`, a public route, with 2 to 6 bill ids
   in the order given (extra ids, repeats, and anything that is not an id are dropped). It shows:
   - **At a glance:** each bill linked to its page, with its legislature, session, stage, sponsors
     (three named and a count of the rest), introduced date, and last action with its date.
   - **How they differ:** the stored synthesis (below) when there is one.
   - **Summaries:** the stored plain summary (K-12, K-53) and the parts of the stored detailed
     summary (K-54) of each bill, part by part.
   - **What each bill does, section by section:** the `sections` of each detailed summary lined up
     by shared words. A section joins the row whose sections share the most of its content words
     (Jaccard of 4-letter-or-longer words, stop words removed, plural s dropped) at 0.2 or more,
     one section per bill per row; else it starts a row of its own. Rows covering more bills come
     first, each labelled with up to three shared words; a row of one bill says "Only in one bill".
     This is matching by words, not meaning, and the page says so. It is pure and small (at most
     72 sections), so the page runs it on render; no table stores it.
   - **Add a similar bill:** the machine-matched bills (core.related_bills) of the bills on the
     page, from legislatures not already there, best match first, each one link that adds it.
     Each bill in At a glance has a Remove link while more than two remain. No scripts are needed.
   - The page does not require bills from different legislatures: two bills from one legislature
     (two sessions of one bill, say) can be compared too. The bill page and "Add a similar bill"
     only offer bills from other legislatures.
2. **The synthesis** is a new job kind, `compare_bills`, run by the text worker as
   `kestrel_normalizer` (rule 24), which writes `core.bill_comparisons`:
   - It reads **only stored summaries**, never the full text: each bill's newest detailed summary,
     or its newest plain summary when it has no detailed one, at most 6,000 characters a bill. A
     bill with neither fails the job at once (the page does not offer the request then). The model
     sees each bill under a label such as "WA HB 1128" and answers JSON with `overview` (2 to 4
     sentences), `common` (what all do), and `differences` (up to 8 topics, each with how each bill
     handles it). The job keeps only those keys, maps the labels back to bill ids, drops unknown
     labels and topics left with fewer than two bills, and caps every item.
   - Same model setup as the summaries (decision 0010): `GeminiModel`, `SUMMARY_MODEL_API_KEY`,
     `SUMMARY_MODEL`. No new provider and no new key.
   - Rows are keyed by the sorted bill ids (`set_key`), the prompt version (`k58-v1`), and the
     SHA-256 of what the model read (`inputs_key`). A rerun with the same summaries asks the model
     nothing. `inputs` records, per bill, which summary was read: its source (detail or plain), its
     version, and when that summary row was written (`summary_at`, also part of `inputs_key`). The
     page picks the newest row written from the summaries each bill shows now (its newest live
     detailed summary, else its newest live plain summary), so a bill that goes back to an earlier
     version shows the row written from it. With no such row it shows the newest row, says
     "Written before the newest summaries of ..." for each bill whose summary changed, and offers
     to write it again.
   - The worker runs `compare_bills` jobs in a pass of their own before the detailed summaries,
     only when the model key is set, at most `COMPARE_RUN_LIMIT` (default 10) per invocation and
     `COMPARE_DAILY_LIMIT` (default 100) rows in any 24 hours for the whole site. Past either, jobs
     wait. At about 6,000 input and 1,500 output tokens a comparison, 100 a day costs cents.
     Priority 4: a reader is waiting, so it goes before live text (5).
   - The page labels it **"AI-generated"**, with the model, the day it was written, that it was
     written from the stored summaries and not the full text, and its as-of time and source.
3. **Asking for a synthesis** is a server action on the comparison page. The page is public, so
   the action checks the session itself (`requireUserId`, as Track does); a signed-out reader sees
   a sign-in link instead of the button. The action inserts one `ingest.jobs` row
   (`kind = 'compare_bills'`, `payload = {bill_ids, requested_by}`), the same grant the report jobs
   use. **Per-user daily limit: 5 requests in any 24 hours**, counted from those rows under a
   per-user advisory lock, so two requests cannot both slip under it. A new partial index,
   `jobs_compare_requests` on `(payload ->> 'requested_by', created_at) where kind =
   'compare_bills'`, keeps the count an index lookup. A set already waiting is not queued again and
   does not count. No app table: the request holds no workspace data, and the job row is already
   the record of it. The action answers with a redirect back to the page, which says the comparison
   is queued, already being written, or why it was refused (a code in the address, never free text).
4. **Where a policy spread** is a new section on the bill page, "Where this policy spread", when the
   bill has matched bills in other legislatures: the bill and those bills (core.related_bills, not
   same-jurisdiction), ordered by introduced date, else the first action, else the first version
   date; bills with no date go last. A sentence above names the first legislature and its date and
   the order of the rest ("First introduced in Oregon on Mar 1, 2026, then Washington, then
   Idaho."). It is at most 11 bills, always fewer than 20, so it is a **table, never a chart**
   (AGENTS.md section 8). Each row links to its bill and gives its stage and shared text. A
   "Compare with similar bills" button opens the comparison of the bill and the best match in each
   other legislature, up to 6 bills. Both reads are cached with the bill's tag.
5. **Migration.** Alembic `0012` creates `core.bill_comparisons` and the ingest.jobs index. The
   index takes a share lock on ingest.jobs, which every worker writes, so the migration sets
   `lock_timeout = '15min'` and `statement_timeout = '20min'` (decision 0063). Production had
   67,004 job rows (22 MB) on 2026-11-22, so the build takes seconds.

## Consequence

- The spread is one hop: the bills matched to this bill. A policy that moved A to B to C, where C's
  text no longer overlaps A's, shows only from B's page. A graph walk can come with M3 (spec
  section 9) if readers need it.
- The spread and the comparison both depend on K-54's related bills, which exist only for bills
  with stored text. On 2026-11-22 production had no related-bill rows yet (the `--related`
  backfill had not run), so the spread appears as text arrives.
- Every date and description on the page comes from live rows: withdrawn actions and versions,
  which the normalizer keeps with `removed_at` set, are skipped in the last action and in the
  spread's fallback start date. The last action's date and description come from one row.
- Changing the prompt means bumping `COMPARE_PROMPT_VERSION`; old rows stay, and the page shows the
  newest row that matches the current summaries.
- `core.bill_comparisons.bill_ids` is an array, so it has no foreign key. Bills are removed by
  `removed_at`, not deleted, and the page reads only live bills, so a stale row is never shown for
  a missing bill.
- The per-user limit counts requests, not rows written: a request that fails still counts. The
  site-wide daily limit bounds the cost whatever the per-user limit is.
