# 0899 AI answers read whole bills

## Context

Every Ask AI answer with a reader's key read at most `TEXT_CAP = 48_000` characters (lib/ai/presets.ts), whatever the model: a Washington tax bill was cut to its opening for gemini-3.5-flash-lite, whose window holds about a million tokens. Chrome's built-in model read at most 12,000 characters. The owner (K-1028): "make sure the models can ingest bills of any size (up to a reasonable amount)." Decisions 0681, 0682 and 0695 set up the answers, the panel and its progress lines; the spec says nothing on how much text a model reads.

## Decision

**Window by model.** `lib/ai/providers/windows.ts` lists the context window of each suggested model, from OpenRouter's public model list (`https://openrouter.ai/api/v1/models`, read 2026-12-23): 1,000,000 tokens for Claude Haiku 5.5 and Sonnet 5.5, 1,050,000 for GPT-6 Luna, 6.1 Terra and 6.2 Sol, 1,048,576 for Gemini 3.5 Flash-Lite, 3.8 Flash and 4 Hydrogen, and the same under OpenRouter's ids. A dated id reads as its model. Any other id, OpenRouter's `:free` ids included, gets a cautious 32,000 tokens. The free default `meta/muse-ember-1.1:free` was not in that list on that date, so it is read with the cautious window.

**Estimate.** Three characters a token (`CHARS_PER_TOKEN`): English prose runs about four, and bill text with section numbers and citations somewhat fewer, so three over-counts rather than under-counts. A call keeps 10% of the window and 1,000 tokens free for the estimate's error and framing, and sets aside the instructions and the answer's own output budget. A text that fits what is left is sent whole.

**Parts.** A longer text is split at section breaks (a blank line between sections; a line break when no section break is in reach; the limit only when neither is). Each part is read with a notes prompt (the same rules, the task named, every number, date, name and section kept as written), at most 1,200 output tokens each, fewer when many parts' notes must fit the final call together. The answer is then written from all the notes in order, in a prompt that says so. "What changed" splits both versions, earlier first. Parts run two at a time (`PART_CONCURRENCY`), so a per-minute token limit is not met at once; no new part starts once the reader cancels; each part sends a `progress` event, and the panel says "Reading part 2 of 5 of the bill text..." and then that the answer is being written from the notes. Each call has its own 120-second limit (decision 0681). Every run renews its claim every 30 seconds from its start until it settles, whatever call it is waiting on, so a long run is never taken over after the claim's 90 seconds; the renewal stops when the run ends. A notes call shows the reader no words, so while its words arrive it sends an `alive` event at most every 5 seconds (Chrome's model repeats the part's step instead), and the panel's 90-second no-progress stop (decision 0695) waits on a model that is still writing. A part whose notes come back empty fails the run: an answer is never written from less than the whole text read.

**Ceiling.** One run reads at most 3,000,000 characters (half each for "What changed"). Past that the answer is marked truncated and its details say exactly how many characters were read, of about how many.

**Refusals.** When a provider answers 413, or 400/422 with words that mean the input is over the window ("prompt is too long", "context length", "maximum context", "input token count"), the run falls back once: a whole text is read in parts of half its length, and a refused part is split in half, once for the whole run. Any further refusal fails the run with the usual provider error. A 429 is never read as too long: rate limits and quota errors keep their message, and a rate limit adds one sentence that a free key often allows only so many tokens a minute and a long bill can use them all.

**Size before a run.** For a signed-in reader, `GET /api/ai/outputs` also returns each version's stored characters, summed from the sections' offsets without reading any text. When a run with the reader's key would read at least 100,000 characters (each version counted only up to the ceiling it is read to), the status row says "Uses about N tokens with your key." (two figures). 100,000 characters is about twice the former cap: below it a run costs about what every run already cost a reader, and above it a run can reach a free key's per-minute limits. No price is shown; providers price differently and change prices.

**Chrome's built-in model.** One call still reads at most 12,000 characters (`ON_DEVICE_TEXT_CAP`). A longer text is read in parts of that size, each in a fresh session (a session keeps what it read), one at a time, with the same progress lines, up to 60,000 characters (`ON_DEVICE_READ_LIMIT`): five parts and the answer. This limit is an estimate from decision 0695's timings (1.5 s to the first word with the model loaded, 16 to 24 s cold), not a measurement: this environment has no Chrome model to time. Five parts and the answer take about a minute with the model loaded. `GET /api/ai/input` returns the text up to that limit with its stored size and whether it was cut.

**One read.** The text is read once per run, in one query for every version the run needs (`readSources`), bounded by the ceiling in the database (`char_start < ceiling`, `left(body, ceiling)`). It is the stored text, not the reading page's copy with line-end hyphens rejoined, which took a second query and a second copy. Parts are slices of that one string; nothing is hashed again.

**Old cut answers.** An answer stored with `truncated = true` and no `params.read` was cut at the former cap. It is never served for a new request: when the cache key finds one, the new answer takes a second key (`sha256(key + "\nread=whole")`), so the old row, public or private, is never touched. `GET /api/ai/outputs` lists it with `stale: true`, as its own entry beside a newer answer from the same model; the panel shows a newer answer first, offers "Run my model" when the reader's model has only a stale answer, and still lets a reader open the old one, whose details say truthfully that only the opening was read. Every new answer stores `params.read = 2` and `params.parts`.

**Details.** "Only the opening portion was read" shows only for an old cut answer. Otherwise the details say the whole text was read, and in how many parts when more than one, or exactly how much was read past the ceiling.

**Before the text is read.** A reader who has left (a request signal already aborted) gets nothing read and nothing claimed, and a signal that fired before the run's listener was added still stops the run before any call and releases its claim. A reader at the daily limit is refused before the text is read; the claim checks the limit again in its own transaction, which is what holds.

**On-device prompts.** An on-device answer read in parts stores the notes and final prompts it ran, as a key answer does.

**Truncation.** The database sends at most the ceiling of any one section; a section longer than that is recorded as cut even when it is the only one and has no heading.

**Screen readers.** Before the first words, the step a run is on is a status line outside any busy region, so it is announced as it changes; the ticking seconds beside it are hidden from announcements. The box is busy only while the answer's own words stream. The "checking for saved answers" row is not busy either. Both panels share one stream box (`components/ai/panel/StreamBox.tsx`).

**Unchanged.** The assistant's own bill-text tool (lib/mcp, lib/assistant) and subject answers (facts, not bill text) read as before. `MAX_INPUT_CHARS` in services/ingest's summarize.py is not changed; that job is off.

## Consequence

- A bill of any reasonable size counts in full: a fact only in the last section reaches the answer.
- A long bill with a small-window model costs the reader more calls and more time; the panel says how many tokens before the run and which part it is on during it.
- The stored prompt of an answer read in parts holds the final prompt with `{{NOTES}}` and the notes prompt with `{{N}}` and `{{M}}`.
- Old cut answers stay stored and listed; a reader regenerates one by running their model.
