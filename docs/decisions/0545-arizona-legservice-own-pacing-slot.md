# 0545 The Arizona legservice calls keep their own pacing slot

- Date: 2026-12-05
- Task: K-495 (follow-up to decision 0540)

## Context

Decision 0540 paces the Legislature's legservice calls at one a second, under the written grant that overrides robots.txt for `/xml/legservice.asmx`. The first production backfill (run 69823 on Kestrel-1, started 2026-12-05 02:35 UTC) made one call every two minutes instead: `Sessions` at 02:38:42 and `BillsBySessionID` at 02:40:44, then sleeps.

The cause is the shared pacing table, not robots.txt handling for the service URL. The text worker reads Arizona bill PDFs (`www.azleg.gov/legtext/...`) through `PoliteClient`, which honors robots.txt's `Crawl-delay: 120` for that host. With shared pacing (decision 0079) every request reserves its host's next slot in `ingest.host_pacing`: `next_at = greatest(next_at, now) + step`, then sleeps until the slot it was given. The PDF reader's step is 120 seconds. `AzLegHttp.call` reserved the same row, `www.azleg.gov`, so each call waited for the slot before it, which the last PDF had pushed 120 seconds ahead. Production showed one PDF every two minutes in the same window, interleaved with the two service calls, and the host's `next_at` 166 seconds ahead.

The same client would also have slowed itself: once it read robots.txt for any other www.azleg.gov page, the 120-second Crawl-delay became its interval for the host, and the service calls used the host's interval.

## Decision

1. `AzLegHttp.call` paces under its own key, `endpoints.PACING_KEY` (`www.azleg.gov/xml/legservice.asmx`), in the in-process spacing, the file lock and `ingest.host_pacing`. The key is never a robots.txt host, so no Crawl-delay applies to it, and its interval is the client's own: one call a second or slower (`MIN_INTERVAL`, rule 12).
2. Every other www.azleg.gov URL keeps the host's slot and robots.txt's 120 seconds, as before. The grant covers the service path and nothing else (decision 0540).
3. The host therefore sees at most one service call a second plus one PDF every two minutes. The Legislature granted the service and set no rate; one PDF per 120 seconds on top is the host's own Crawl-delay for other pages.

## Consequence

- The ~6,000-call backfill takes about two hours instead of days.
- `ingest.host_pacing` gains one row, `www.azleg.gov/xml/legservice.asmx`. The table's key is any text; no migration.
- `tests/fast/test_k495_az_pacing.py` fails on the old code: two calls 120 seconds apart, and a call held behind a PDF's reserved slot.
