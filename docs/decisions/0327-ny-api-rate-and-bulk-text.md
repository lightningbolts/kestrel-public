# 0327 The NY Senate API at 9 requests a second, and New York bill text in bulk

- Date: 2026-11-28
- Task: K-247
- Builds on: decisions 0045 (the legislature-issued key and the API's limits), 0207 (the New York
  fast adapter), 0079 (shared pacing), 0272 (California text through `publish_text`), 0281 and
  0313 (the text fleet and `publish_texts`), 0314 (robots.txt by RFC 9309)

## Context

New York's versions all point at a PDF on legislation.nysenate.gov
(`/pdf/bills/<session>/<printNo>`; the fast adapter writes it over https, Open States over http).
The text fleet reads them one PDF at a time at 1 request a second, behind about 345,000 queued
texts across all states. Open Legislation (`/api/3`) serves the same print text as plain text,
every amendment version of a bill in one response.

The API needs the free key the Senate issues to anyone (decision 0045), stored only as the
`NEW_YORK_API_KEY` production secret. From December 1, 2026 it limits each key to 10 requests a
second and 4 at once, and rejects `full=true` on bill listings, so bulk text must come one bill
at a time. Everything Kestrel fetches has been paced at 1 request a second per host (rule 12).

On 2026-11-29 the owner approved, in chat, running the NY API at about 9 requests a second,
keeping a buffer under the limit, and a bulk-text adapter that takes New York's text from the API
instead of the per-page fleet.

Checked on 2026-11-28 with the fixture User-Agent: `legislation.nysenate.gov/robots.txt` is
`User-agent: *` with no rules and no Crawl-delay; the Assembly's text page
(`nyassembly.gov/leg/?...&Text=Y`) shows the LBDC print text, margin numbers and page headers
included. Read by the new plain-text reader, the text of S1234 and A500 of 2025 equals, character
for character, what `pdf_lines.extract` reads from their PDFs, with the same page and line table.
The JSON itself could not be fetched without the key.

## Decision

1. **A per-host rate, by approval only.** `http.HOST_RATES` maps a host to its approved rate and
   the decision that approved it. It has one entry: `legislation.nysenate.gov` at 9 a second
   (this file). `PoliteClient`, `FtpClient` and the text fleet (which asks the client for each
   host's interval) space that host's requests 1/9 s apart; every other host keeps 1 a second. A
   longer robots.txt `Crawl-delay` still wins. `KESTREL_HOST_RATES` (`host=rate,...`) may lower an
   approved rate on one machine, and is ignored for any other host or a higher rate.
2. **One budget for the whole host.** The keyless PDFs share the host with the API, and the
   pacing is per host, so the fleet's PDF fetches, the live adapter and the bulk text together stay
   at 9 a second. Shared pacing (`ingest.host_pacing`, decision 0079) pads each slot by 0.25 s for
   other hosts; an approved host's slot is not padded, since its rate already carries the buffer
   (padding would turn 9 a second into under 3). Without the database, the file-lock fallback
   doubles the gap as before (4.5 a second). The Open States scraper container paces itself and
   keeps 1 a second.
3. **Bulk text: `adapters/ny_nysenate/text.py`, source `ny-nysenate-text`.** Each start reads the
   New York versions with no text whose URL is such a PDF, for the session years followed (the
   current one, and the next from December of an even year) or `--session`, groups them by bill,
   and asks `bills/<session>/<base>?view=default&fullTextFormat=PLAIN` once per bill, from up to 4
   threads (the key's limit at once). A 429 waits 1, 2, 4 s and tries again; then the bill waits
   for the next start.
4. **Raw first, then the fleet's own writer.** Each response goes to object storage from its fetch
   thread and its `ingest.raw_objects` row is committed, 25 to a statement, before it is read
   (rule 3). `read_plain` splits the text into its printed pages (a margin number 1 after higher
   ones starts a page) and reads the margin-numbered lines as `pdf_lines` does, so a version from
   the API and one from a PDF diff and cite alike; a text with no margin numbers (a resolution)
   reads with the plain-page rule and no line table (decision 0077). The texts are written by
   `text.fetch.publish_texts`, 50 to a call: text, line map, sections, neighbour diffs, summary,
   detail and related-bills jobs, exactly as the fleet writes them.
5. **Only empty versions.** A version that already has text keeps it. The text is the same print,
   and its stored copy may come from the PDF. Change detection is the text's own hash:
   `publish_texts` writes nothing for the same text again. Text is not part of the bill snapshot,
   so `content_hash` and `changed_at` never move (rule 4), and no event is recorded in any run.
6. **The fleet's jobs.** Once a version has text, its waiting `fetch_text` job (pending or failed)
   is marked done, so the fleet makes no page fetch for it; a running one finds the text and stops.
   The normalizer still queues the jobs: without the key the fleet's PDFs are New York's only text.
7. **Runs and the key.** One `ingest.runs` row per start. The first, with no cursor in
   `ingest.cursors` (`ny-nysenate-text`, New York), is a backfill (rule 5); later ones are live.
   Without the key it prints `ny-nysenate-text: skipped: no key (NEW_YORK_API_KEY)` and opens no
   connection (decision 0045). The key travels only inside `KeyedClient` (decision 0207); stored
   URLs and errors carry none.
8. **Cron.** `7,37 * * * *` under its own `flock`, in `infra/cron/crontab`, commented out like the
   New York adapter's line until the owner turns it on.

## Consequence

- **Load time.** 2025-2026 has roughly 25,000 to 27,000 bills and resolutions (about 20,000 bills,
  as decision 0207 estimates, plus resolutions). One request per bill at 9 a second is about
  48 minutes; with the writes, about an hour for the whole session, against well over a week of
  page fetches in the fleet's queue. Bills the fleet already filled cost nothing. After that each
  start fetches only bills with a new, empty version.
- The live adapter (decision 0207) also speeds up: its bill fetches on the same host are paced at
  9 a second; the Assembly's vote pages stay at 1.
- Each text queues its summary jobs, as the fleet's do: the language model cost of about 30,000
  New York versions comes sooner, not in addition.
- **Not checked against the real API** (the key exists only as the production secret): that
  `fullTextFormat=PLAIN` fills `fullText` in the default view as documented, and that its layout
  is the Assembly page's. A shape change fails the bill with an error, not a wrong text. Recording
  real responses is one command (`record ... --text`, in the fixtures' README).
- Rule 1's key stays where decision 0045 put it. Until the worker (or the archbox stand-in) has
  `NEW_YORK_API_KEY`, every start skips and the fleet keeps reading the PDFs.
