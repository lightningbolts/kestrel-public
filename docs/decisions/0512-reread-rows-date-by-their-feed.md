# 0512. A re-read job's rows take their source time from the live feed

## Context

Every panel and every MCP tool dates a row by the newest succeeded run of the adapter that last wrote it (`runAsOfSql`, decision 0500). A re-read job, such as `congress-renormalize` (decision 0400), re-parses stored payloads under its own adapter name, so the rows it touched kept that one run's time. On 2026-12-04, 490 Congress bill and version rows still read "as of" 2026-12-01, the date of the one re-read run, while govinfo, the feed they come from, had been checked minutes before.

The MCP `get_bill_text` tool filled the gap before a version's first section with one newline for each character. A third of versions have such a gap (the printed title block, which no section holds), with a median of 315 characters, so the text often opened with hundreds of empty lines.

## Decision

- `REREAD_FEED` in `apps/web/lib/data/public.ts` maps each re-read job to the live feed whose source it re-reads. `runAsOfSql` dates a re-read row by that feed's newest succeeded run. Today the map has one entry: `congress-renormalize` reads as `govinfo-billstatus`. A new re-read job adds itself there.
- `sliceText` keeps every offset the same (`start`, `end` and `next_start` are still stored character offsets), but a gap reads as at most two newlines, and a gap at the very start of the text reads as nothing. A page's text can now be shorter than `end - start`. Callers page by `next_start`, never by the text's length.

## Consequence

Congress rows from the re-read show govinfo's real check time. An assistant reading bill text gets the text without a screen of empty lines. The source name was already right, because `lib/sources.ts` names `congress-renormalize` as govinfo.
