# 0010 Bill text, printed lines, summaries, and version diffs

- Date: 2026-11-20
- Task: K-12

## Context

K-12 builds the text fetch job, `core.bill_version_lines` from the printed PDF, summaries cached
per version and prompt version, and the version diff on the bill page (spec sections 6, 9, 16).
A few points in the spec did not fit our rules, and a few were silent.

## Decision

1. **PDF extraction uses pypdf, not pdfplumber.** pdfplumber needs pypdfium2, a binary wheel well
   over 1 MB (AGENTS.md section 7). pypdf 6.9.2 is pure Python, BSD-3, about 330 KB, with no
   dependencies and no network at run time. Its layout mode keeps the margin line numbers as a
   leading column, so `kestrel_ingest.text.pdf_lines` reads the printed page and line of each
   numbered line from that column. Page headers, the cover block, and unnumbered lines are left
   out of the line table and the text. A printed line counts only when its number is the next one
   expected on the page.
2. **The diff uses the standard library, not diff-match-patch.** `kestrel_ingest.text.diff` is a word
   diff (words, punctuation, and whitespace runs as tokens). It anchors paragraphs with `difflib`,
   then runs a token LCS inside each changed block, with a `difflib` fallback on very large blocks.
   Whitespace never counts as a change, so reflowed lines do not show as edits.
3. **Diffs are precomputed in a new table, `core.bill_version_diffs`** (migration
   `k12_version_diffs`). The spec does not name one. Rule 25 says no page runs heavy work when it
   opens, and a 13-page diff is too slow for a Workers request. The text job diffs a new version
   against every other version of the bill with text, earlier to later by ordinal and date, so any
   pair a user picks is ready. Each hunk carries the [page, line] where its change starts in both
   versions. `diff_version` (`k12-v1`) marks the algorithm, so a later change can recompute.
4. **The text job is an `ingest.jobs` job run by the normalizer role.** The normalizer queues
   `fetch_text`; `python -m kestrel_ingest.text.worker` (cron, every 5 minutes) claims due jobs with
   `FOR UPDATE SKIP LOCKED`, retries with exponential backoff, and marks a job `dead` at its last
   attempt or when the payload cannot be parsed (not a PDF, or no margin numbers). It connects as
   `kestrel_normalizer`, the only writer of `core` (rule 2). Each worker invocation is one
   `ingest.runs` row with adapter `bill-text`, which the stored payloads cite. The PDF goes to the
   raw store and `ingest.raw_objects` before parsing (rule 3). The extracted text goes to the same
   object store under `text/<hh>/<sha256>.txt`, named in `core.bill_versions.text_object_key`.
   `R2RawStore` gained a `get` so the job can read other versions' text back.
5. **Summaries call Gemini over plain HTTPS from the worker only.** The spec names Gemini
   Flash-Lite. The job uses the synchronous `generateContent` endpoint with the key in
   `SUMMARY_MODEL_API_KEY`; the model id defaults to `gemini-3.5-flash-lite` and can be changed with
   `SUMMARY_MODEL`. Batch mode and the local fallback model in the spec are not built yet; at our
   volume (a few hundred versions a week) the synchronous endpoint is enough. Without a key the
   worker leaves `summarize` jobs pending. Summaries are cached by version, compared version,
   style, and prompt version (`k12-v1`); a rerun asks the model nothing. Each version gets a plain
   summary and a "what changed" note against the version before it. No web route triggers model
   work, so rule 18 has nothing to limit yet.
6. **Section rows (`core.bill_version_sections`) are left to K-17**, which needs them for amendment
   drafting.
7. **Fixtures.** HB 1128 (2025-26) has three versions of its text (original, substitute, second
   substitute) plus the passed and session-law prints. All five PDFs were recorded once from
   `lawfilesext.leg.wa.gov` (no robots.txt, so nothing is disallowed) at 1 request per second with
   `python -m kestrel_ingest.text.record`. That machine had no `KESTREL_BOT_DOMAIN` or
   `SCRAPER_CONTACT_EMAIL`, so the recorder sent the fixture User-Agent from decision 0003, with no
   contact email; the manifest records it. The recorder adds the email from the environment when
   it is set and never hard-codes one. The 21 sampled lines in `tests/text/test_pdf_lines.py` were
   checked by eye against the rendered pages.

## Consequence

- Before the first live text run, set `KESTREL_BOT_DOMAIN` and `SCRAPER_CONTACT_EMAIL` on the
  worker; `live_user_agent()` refuses to start without them.
- Changing the diff algorithm means bumping `DIFF_VERSION` and recomputing stored diffs.
  Changing a prompt means bumping `PROMPT_VERSION`; old summaries stay as history.
- A bill with n texted versions stores n(n-1)/2 diffs. Washington bills rarely pass five or six
  versions, so this stays small.
- Printed-line extraction depends on Washington's PDF layout. Another state's text needs its own
  line reader.
