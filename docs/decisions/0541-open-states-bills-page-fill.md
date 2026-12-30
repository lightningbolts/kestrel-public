# 0541 Fiscal notes for the bills Open States holds, through the page fill

- Date: 2026-12-04
- Task: K-489 (with the planned K-493, folded in)

## Context

The fills of decisions 0521 and 0530 give an adapter's own bills the notes their stored pages name. In production many states' bills were written by Open States, not by the state adapter, so those bills have no adapter source key and the fills skip them. `link_fill ia-legis` (K-468) found nothing: all 7,760 Iowa bills are Open States' (`core.bill_source_ids` source `openstates`: 3,529 in 2023-2024, 4,231 in 2025-2026), and ia-legis, started out of session on 11-28, has stored only 392 Session Daily lists and no billHistory page. il-ilga holds only the 221 104th General Assembly bills that changed since it started (decision 0188's first run commits no bill), so the K-478 `link_fill il-ilga` run found 221 pages and 2 notes.

### The gap, per fiscal reader (production, read-only, 2026-12-04)

Current session: the jurisdiction's latest session with bills that is not a special session (Illinois: the adapter's cursor's General Assembly, the same). "Open States only": the bill has an `openstates` source id and none from the adapter. The readers K-477 added (North Carolina, Virginia, Wisconsin; decision 0529) merged while this task was open and are included.

| Adapter | Session | Bills | Adapter holds | Open States only | Of those, types with notes | Wired |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| de-legis | 153 | 1,299 | 0 | 1,299 | - | no (below) |
| ia-legis | 2025-2026 | 4,231 | 0 | 4,231 | 4,140 (HF 1,856, SF 1,168, HSB 630, SSB 440, HJR 23, SJR 23) | yes |
| id-legislature | 2026 | 817 | 763 | 54 | 54 (H 28, S 26) | yes |
| il-ilga | 104th | 12,983 | 221 | 12,762 | 9,979 (HB 5,784, SB 4,195) | yes |
| ks-kslegislature | 2025-2026 | 1,483 | 1,483 | 0 | - | no gap |
| ky-lrc | 2026RS | 1,737 | 1,737 | 0 | - | no gap |
| la-legis | 2026 | 2,616 | 2,616 | 0 | - | no gap |
| mi-legislature | 2025-2026 | 4,306 | 3,762 | 544 | 0 (HR 373, SR 146, SCR 16, HCR 9) | no (below) |
| nc-ncleg | 2025 | 2,342 | 2,342 | 0 | - | no gap (special 2025E1: below) |
| mo-legislature | 2027 | 998 | 998 | 0 | - | no gap |
| ne-legislature | 109 | 1,847 | 1,847 | 0 | - | no gap |
| nm-nmlegis | 2026 | 812 | 812 | 0 | - | no gap |
| oh-solar | 136 | 2,709 | 2,708 | 1 | 1 (HB 886) | yes |
| pa-palegis | 2025-2026 | 5,291 | 5,290 | 1 | - | no (below) |
| va-lis | 2026-2027 | 3,197 | 488 | 2,709 | (HB, SB, HJ, SJ, SR) | no (below) |
| wi-legis | 2025 | 2,749 | 2,749 | 0 | - | no gap (special 2026S1: below) |

South Carolina's statements (decision 0529) come from their own runner, not a fill reader, and it already reads the listing page of every bill of the biennium whoever wrote it (`states_live.due_bills` reads `core.bills`), so its 8 Open States bills are covered.

In every row the Open States identifier is the bill type, a space, and the base number (no other form), so the identity columns name the bill exactly.

## Decision

1. **One mechanism.** A fiscal reader may declare `link_fill.OpenStatesBills`: the bill types its office writes notes on, a function from (session identifier, bill type, base number) to the source key the adapter gives that bill, and optionally the session (default: the jurisdiction's latest session with bills that is not a special session, so a special session of a few bills never hides the regular one). `link_fill.held(conn, reader)` is the adapter's own bills, then the current session's bills of those types that Open States holds and the adapter does not, keyed as the adapter keys them. Bills are matched by jurisdiction, session, and identity (rule 6), not by text. Both fills use `held`: `link_fill.fill` maps the keys to bill ids through it, and each wired reader's `_read` and `pages` iterate it. A reader that declares nothing behaves as before.
2. **The page fill** (`python -m kestrel_ingest.fiscal.page_fill <adapter> [--limit N] [--dry-run]`, decision 0530) fetches, once, the page of each covered bill the raw store does not hold, through the shared client (robots.txt and Crawl-delay, the per-host pacing shared by every worker under `run.sh`, the rule 13 User-Agent). Each page is stored raw first (rule 3) under the adapter's source and the URL the adapter builds and its reader looks up (no longer the response's URL, so a redirect cannot make a page look missing forever), and the links go against the bill Open States wrote through `commit.write_fiscal_links`, as one `backfill` run with no events (rule 5). A second run fetches and writes nothing; `--limit` splits a run; `--dry-run` fetches and writes nothing and opens no run. A refused page (not 200) or a network error is an error for that bill alone, which the next run asks for again. A module may define `page_error(body)`: a 200 page that is not the page it reads (Iowa's firewall answers a 200 bot-check page in place of a page, decision 0542; its recorded copy is a test fixture) is stored (rule 3), is an error for that bill alone, and counts as missing on the next run, which asks for it again. Telling a stored page from a refused one means reading each stored page once a run, as the link fill already does. It runs in slot.sh's catch-up lane (`kestrel_ingest.fiscal`).
3. **The link fill** reads the pages stored for the Open States bills too, so a later `link_fill <adapter>` or live read keeps them. An Open States bill with no stored page yet is not an error there (the page fill fetches it); an own bill's missing page still is.
4. **Iowa** (`ia-legis`): the key is `<GA>/<billName>` (`91/HF2801`, the adapter's `IowaAdapter.ref`), the General Assembly from the session (`2025-2026` -> 91, the inverse of `parse.session_identifier`), the name the type and number with no space, as `parse.BillName.name` prints it. Types: HF, SF, HSB, SSB, HJR, SJR. Simple and concurrent resolutions (HR, SR, HCR, SCR, 91 bills) get no LSA note and cost no request. The page is the billHistory page; robots.txt disallows only `/chambers/`.
5. **Illinois** (`il-ilga`): the key is `<session>/<code>` (`104th/HB1016`, `parse.source_key`), for the cursor's General Assembly only (its GaId and SessionId build the status page URL). Types: HB and SB, the bills the Fiscal Note Act covers; resolutions, constitutional amendments and appointment messages (AM, which the adapter does not read) are left out. `page_error` is the status page parser's refusal.
6. **Idaho** (`id-legislature`): the key is `<year>/<number>`, the number padded as the site pads it (`H0500`, `HCR020`). Types: every measure type but proclamations. `page_error`: no `bill-table`.
7. **Ohio** (`oh-solar`): the key is `general_assembly_<session>/<type><number>` in lower case (`general_assembly_136/hb886`). Types: HB, SB, HJR, SJR.

## Gaps left, and why

- **Delaware.** de-legis holds no bill in either session (1,299 and 1,227 are Open States'), though its backfill run of 11-28 succeeded: its cursor has no `ids` map, and a BillDetail page needs the site's LegislationId, which no identifier gives. Mapping would mean paging the All Legislation list (a POST of 20 bills a page) for the ids. That is the adapter's own backfill's job, and why it committed nothing is an adapter question, not a fill one; left for a follow-up task.
- **Michigan.** The 544 bills only Open States holds are all resolutions (HR, SR, HCR, SCR), which the fiscal agencies do not analyze. Wiring would fetch nothing, and Michigan's page URL also needs the introduction year, which the identifier does not give.
- **Pennsylvania.** The notes come from the session's one Bill History XML export, not a page per bill. SB 170 is the one bill the adapter does not hold, so the export does not list it; there is no page to fetch.
- **Virginia.** The adapter fetches a bill's history by LegislationID, which only its runner's cursor maps for the session it reads now; no identifier gives it, and Open States' Virginia sessions (the `2026-2027` biennium, the `2026` regular and `2026S1` special sessions) do not line up one to one with the LIS session codes the reader keys by (`20261`). Wiring needs an id lookup per bill; left for a follow-up task.
- **Special sessions** (North Carolina 2025E1: 5 bills, Wisconsin 2026S1: 2, Virginia 2026S1: 312). Not the current session by the rule above; the adapters key special session bills by their own session codes, which a later task can declare per reader.
- **The 2023-2024 Iowa bills (GA 90, 3,529 bills) and the 103rd Illinois General Assembly (13,376).** Not covered: the mechanism covers the current session only. GA 90's notes are of historical use (those bills are dead or law) and would cost about one more hour of requests; the reader takes them as is if a later task adds a session option to `OpenStatesBills`. Illinois's past assembly would need its own GaId and SessionId, and costs another day and a half at the Crawl-delay.

## Consequence

- Production requests: Iowa 4,140 billHistory pages at one a second (about 70 to 100 minutes); Illinois 9,979 status pages at the site's 10 second Crawl-delay (about 28 hours, so it runs in `--limit` slices); Idaho 54 (about a minute); Ohio 1. A bill of a type with no notes costs nothing.
- The packages are link-only (decision 0301); the roll-up still counts only parsed notes.
- When an adapter later reads one of these bills itself, its source key is the one the fill used, so its live read finds the stored page and keeps the links.
