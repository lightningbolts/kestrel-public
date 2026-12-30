# 0392 Honest bill text and fiscal panels, and safe outside links

## Context

On 2026-11-30 production showed four untrue or unsafe things on bill pages (K-319).

1. **Oklahoma text.** Every Oklahoma text page first said "Kestrel is fetching the text of HB 1772.
   It usually takes a minute or two", then "Kestrel cannot load the text of Introduced". The
   version's `fetch_text` job was dead with "robots.txt disallows fetching it":
   `www.oklegislature.gov/robots.txt` disallows `/` and `/cf_pdf/` for every crawler, so no fetch
   can ever succeed (AGENTS.md rule 12). `TextFetch` drew the fetching line before
   `/api/text-request` had answered, so even a dead job promised a fetch, and a page without
   JavaScript kept that promise forever.
2. **No read time.** Every text page's source line said "last read time not recorded":
   `BillText` passed `asOf: null`. The web role could not read `ingest.raw_objects`, where the
   fetch time is (decision 0262 left that grant out because the MCP server did not need it).
3. **CBO line.** H.R. 1 said "The Congressional Budget Office has not published a cost estimate"
   although the `us-cbo-links` adapter had never succeeded. `fiscalEmpty()` checked only that the
   legislature has a fiscal reader. The text page printed Washington's OFM line for every state.
4. **Outside links.** Stored outside addresses (a version's `url`, a member's contact form and
   photo, a hearing agenda, a cutoff's or an executive order's source) went into `href` and `src`
   unchecked. Oklahoma's official link had raw spaces, and a `javascript:` address from a source
   would have run.
5. **Version order.** H.R. 1's Enrolled Bill has no date. The U.S. adapter
   (`congress/billstatus.py`, `parse_versions`) sorts versions by date with undated ones last, so
   its ordinal put Enrolled after Public Law, and the page sorted by ordinal.

## Decision

1. **One blocked list.** `apps/web/lib/blockedSites.ts` lists each legislature site Kestrel may not
   or cannot fetch, with its text hosts and whether its fiscal notes are blocked: California's
   leginfo (bot challenge, text only), Oklahoma (`www.oklegislature.gov` and `oklegislature.gov`,
   robots.txt, text and fiscal) and Tennessee (robots.txt, fiscal). `textRequests.ts` and
   `fiscalNotes.ts` both read it. The worker's `UNREACHABLE_HOSTS` (`text/hosts.py`) is now
   `BOT_CHALLENGE_HOSTS | ROBOTS_DISALLOWED_HOSTS` with Oklahoma added, so the normalizer and the
   backlog queue no Oklahoma job and a queued one dies without a request; a test keeps the two
   lists equal.
2. **The server decides first.** Before it draws `TextFetch`, the text page reads the waiting
   version's final answer (`textFinal`, cached with the bill's tag): "blocked" for a blocked host,
   "not_answering" or "unavailable" when the newest `fetch_text` job is dead (the same rules as the
   route, decisions 0221 and 0293). With a final answer the box says it at once with the official
   link, and no request is made. `/api/text-request` answers "blocked" for such a version too.
3. **No false promise.** `TextFetch` first says "Checking for the text of {bill}." and shows the
   fetching line only after the route says a fetch is queued or running. Without JavaScript the
   page shows the checking line and the official link. Copy C-1 to C-3 by Neon.
4. **Read time.** The web role may read four columns of `ingest.raw_objects` (`url`, `source`,
   `fetched_at`, `http_status`; revision `k319_web_reads_text_time`). A version with text carries
   `readAt`, the newest `bill-text` payload at its address with HTTP 200, read through the
   `raw_objects_url` index, and `BillText`'s source line gives it. A text read from a bulk file
   (California's pubinfo zips) or reused from another version's identical file has no payload at
   its own address, and still says the time is not recorded.
5. **Fiscal.** `fiscalEmpty(abbr, state, read)` says an office "has not published" only when a run
   of its fiscal adapter has succeeded (`fiscal.read`); before that it says Kestrel has not loaded
   the office's notes yet (C-4, by Neon). Both bill pages call it; the text page's Washington line
   is gone.
6. **Version order.** Versions sort by stage, then date (an undated version takes the date of the
   one before it in the source's order, so it stays beside its neighbour), then the source's
   ordinal. Stages come from the label: 0 introduced, 1 substitute or reported, 2
   engrossed or passed a chamber, 3 enrolled, 4 chaptered or law. A chamber's stages repeat (the
   Senate reports the House's engrossed bill), so before enrollment a version keeps the furthest
   stage seen so far in the source's order, and a label that names no stage (an amendment filed as
   a version) keeps its neighbour's; enrolled and enacted labels always take their own stage. So
   `pickVersion` and `waitingVersion` choose the enrolled or enacted text. The worker still diffs
   neighbours in ordinal order, so on a reordered bill a step the page lists may have no stored
   diff yet; the page asks for it as for any other pair (decision 0221).
7. **Safe links.** `safeExternalUrl(raw)` (`apps/web/lib/url.ts`) parses with `new URL()`, keeps
   only `http:` and `https:`, and returns `href`, which encodes spaces. Every stored outside address
   in an `href` or `src` on the bill page's versions table, `BillText`, `TextFetch`, `VersionDiff`,
   `FiscalNotes` (through `OutLink`), `MemberCard`, the person page, hearings, civic and executive
   order pages goes through it, and the link or image is left out when it returns null.

## Consequence

An Oklahoma or California text page says at once why Kestrel has no text and links to the official
PDF, and never promises a fetch. The text panel names when its text was read. A bill in a
legislature whose fiscal reader has never succeeded no longer claims its office published nothing.
A source cannot put a script or a broken address in a link.

Follow-ups, not done here:

- **U.S. ingest order.** `congress/billstatus.py` sorts undated versions last, which gives an
  undated Enrolled Bill a later ordinal than Public Law. The page now sorts by stage, but the
  stored ordinal and the worker's neighbour diffs still follow the source's dates. Ordering by
  BILLSTATUS's own list (newest first, reversed) would fix the ordinal.
- **Fleet message.** `text/fleet.py` still writes "a bot challenge" when it skips an unreachable
  host, Oklahoma included; `text/fetch.py` now says which reason applies.
- **Pending Oklahoma jobs.** Open Oklahoma `fetch_text` jobs die on their next claim without a
  request; `python -m kestrel_ingest.text.cleanup` can fail them at once.
