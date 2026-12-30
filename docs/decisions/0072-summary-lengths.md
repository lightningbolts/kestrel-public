# 0072 More summary lengths per bill version

- Date: 2026-11-22
- Task: K-61

## Context

StatePulse let a reader pick a summary length. Kestrel stores a plain summary of each version (K-12, decision 0010; shown by K-53, decision 0064) and a structured detailed summary (K-54, decision 0065). The owner asked for the lengths that serve lobbyists, advocates, and campaigns: one sentence (to share, and for list rows), about 100 words (for client reports and emails), and a legal detail (sections, statutes amended, definitions, effective dates, penalties) for a close reader. StatePulse's `AISummarizationTool.tsx` and `DetailedAISummarySection.tsx` were read for the lengths and prompts only.

## Decision

1. **Storage.** A new table, `core.summary_lengths`, keyed by version and prompt version (`k61-v1`), holds `one_sentence` (1 to 280 characters, by `CHECK`), `hundred_words`, and `legal` (a JSON object), with the model, `input_chars`, `text_chars`, and `created_at`. A length the model did not give is null, and a row holds at least one. One row per model call, like `core.detailed_summaries`, rather than three new styles in `core.summaries`, because the legal detail is structured and `core.summaries.body` is plain text. The normalizer writes it and the web role reads it (rule 2). Alembic `0015`; its foreign key locks `core.bill_versions`, so it sets `lock_timeout = '15min'` and `statement_timeout = '20min'` (decision 0063).
2. **Same job, same call.** The `summarize_detail` job (decision 0065) writes the lengths. When a version needs both its detailed summary and its lengths, one model call answers both: the K-54 prompt gains the three length instructions, and the response schema gains their properties. The bill text, which is most of the cost, is sent once. The detail part of the prompt is unchanged, so detail rows keep `k54-v1`.
   - Versions summarized before K-61 have a detail row and no lengths; the job asks for the lengths alone with `LENGTHS_PROMPT`. A detail missing beside cached lengths (after a detail prompt bump) asks for the detail alone.
   - Both cached: the job asks the model nothing and writes nothing, so a rerun on unchanged text is silent.
   - The job checks the whole answer before writing either part, so a bad answer retries both.
   - One sentence is cut at a word boundary to fit 280 characters (the model is asked for 250). The 100 words keep at most 130 words. Each legal list keeps at most 30 items of 400 characters. An answer with none of the three fails the attempt and retries with backoff.
   - The daily limit (`DETAIL_SUMMARY_DAILY_LIMIT`) now counts distinct versions the model wrote for in the last 24 hours across both tables, so a combined call counts once.
3. **Backfill.** `python -m kestrel_ingest.text.backfill --detail` now also queues the newest version with text of each bill that has no `k61-v1` lengths. The worker's daily limit paces it. It writes no events or deliveries (rule 5). Not run against production in this task.
   - **Cost.** A lengths-only call reads at most 48,000 characters (about 12,000 tokens) and writes about 1,000 tokens. At the spec's model prices ($0.15 per million input tokens, $1.25 per million output, technical spec "Summary cost estimate"), that is at most about $0.003 a version, so about $30 per 10,000 bills, less for short bills. At the default 400 a day that is at most about $1.20 a day. For new versions the lengths ride on the detail call and add only their output, about $0.00125 a version.
4. **The bill page.** The "Plain-English summary" box becomes a segmented control over One sentence, Plain English (the K-53 summary, the default), 100 words, and Legal detail, above the box (design spec section 4). All lengths come from one version: the newest with a plain summary or any stored length. A length with no row has no segment; with one length there is no control; with none there is no box. Each length says "Machine-written", names its length and the version it describes, and gives its model, date, and source line.
   - Each segment is a link to `?summary=<length>#summary`. Without scripts the page loads with the default length, and a click loads the asked length from the server. With scripts, `LengthSwitch` swaps the panel in place and updates the address with `history.replaceState`, so the page does not move (design spec "Stable layout").
   - The text page keeps showing each version's plain summary only.
5. **Not in bill list rows.** The one-sentence summary does not appear under titles in bill lists. Every machine-written text must carry its label, model, and as-of time (AGENTS.md section 8), which a row has no room for; a second line under some titles breaks the aligned rows of K-55 and design spec section 4's row baseline; and only bills with stored text have one, so a list would mix rows with and without it. The one sentence is stored for sharing, reports, and a later list design that can label it.

## Consequence

- Changing a length's prompt means bumping `LENGTHS_PROMPT_VERSION`; old rows stay as history, and the page reads the newest row of each version. A `--detail` backfill then queues them all.
- When K-54's detail prompt is bumped, the next job for a version with current lengths asks for the detail alone, so no length is paid for twice.
- A version whose text the model read only in part says so on each length from `core.summary_lengths`.
