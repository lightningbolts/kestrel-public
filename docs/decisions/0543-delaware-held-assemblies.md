# 0543 The Delaware adapter holds the General Assembly that has the bills

- Date: 2026-12-04
- Task: K-493 (follow-up to decision 0541's Delaware bullet)

## Context

de-legis (K-143, decision 0186) held no Delaware bill in production. All 1,299 bills of the 153rd General Assembly and 1,227 of the 152nd were Open States'. So Delaware had no fast reads, and the K-468 fiscal fill (`link_fill de-legis`) found nothing. Its one backfill run, run 3172 on 2026-11-28, made 12 requests, "succeeded", and committed nothing. Its raw objects show why:

1. **It read the wrong General Assembly.** The runner takes the current General Assembly from the All Legislation page's `SelectedGeneralAssemblyId`. After the November 2026 election the site already selects the 154th (2027-2028), which sits on 2027-01-12 and has no bill yet. The backfill read the 154th's list (`{"Total":0}`, 59 bytes), planned 0 pages, and closed. The cursor got `ga: 154`, `backfill: null` and no `ids` map. Every later run was a live poll that found no change rows, so the 153rd was never read. The fixture tests hid this: `de_fixtures._cut` rewrites the recorded page's 154 to 153.
2. **It dropped every amended bill.** `parse.all_legislation` kept a row only when its whole display text was the bill code. An amended bill shows its amendments in that text ("HB 472 w/ HA 1"), so a full backfill would have skipped every bill with an amendment. Five of the 20 rows on the recorded first page of the 153rd were dropped this way, one of them HB 468, which has a fee impact statement. The recorder skipped the same bills, which is why their pages were never recorded.

`robots.txt` on legis.delaware.gov answers with a redirect to the 404 page, so it sets no rules. The adapter keeps the default 1 request per second through `PoliteClient` (rules 12 and 13).

## Decision

- **Held General Assemblies.** The adapter holds the General Assembly the site selects. Until that one first sits (the second Tuesday of January of its first year, `parse.ga_dates`), it also holds the one before it (`live.held_gas`). The cursor's new `held` list names each General Assembly whose full list a backfill has read. Any run that finds a held General Assembly missing from `held` is a backfill of that list: no events and no deliveries (rule 5). Each list page is stored raw first (rule 3), and progress is saved after each page and every 25 bills. This covers the next General Assembly without a code change. It also heals production's cursor, which has no `held`: the first start after deploy backfills the 154th (one empty page) and then the 153rd.
- **A listed bill is its number.** `all_legislation` reads the row's `LegislationNumber` ("HB 472"), falling back to the display text before " w/ ". Substitutes and amendments are still left out by their parent codes. The K-143 parse test asserted the old rule, so this pull request corrects it.
- **Live keys across the boundary.** Between the election and January, a change row can name a bill of the 153rd while the site selects the 154th. `ref_for` keys such a row by whichever held General Assembly's id map has the bill.
- **No duplicate bills.** The adapter's snapshots match Open States' rows by rule 6 identity (session `153`, bill type, base number; `commit._FIND_BILL`). The bill gains a `de-legis` source key, not a second row. The test checks this.
- **Fiscal notes.** The backfill's snapshots carry each page's fiscal notes and fee impact statements (decision 0521), so the backfill links them itself. `link_fill de-legis` then finds every bill's page by the saved `ids` and has nothing left to write.
- **Fixtures.** Added once with the recorder on 2026-12-04 (rule 14): the five amended bills on the 153rd's first list page, with their actions and roll calls, and the Daily Record of 2026-11-27. The files recorded earlier are unchanged.

## Consequence

- After deploy, the cron start of de-legis runs as a backfill. It reads about 99 list pages of the 153rd (1,964 rows with substitutes) and then each bill family: the bill page, its substitutes, actions, roll call list and roll calls. That is several thousand requests at 1 per second, about two hours, split into 15-minute backfill runs (`KESTREL_BACKFILL_SECONDS`). During those runs no live poll runs. The Delaware General Assembly is out of session until January, so nothing is missed.
- The 152nd is not held (it is past). Its bills stay Open States' only.
- In January 2027 the 153rd drops out of the held list. Its bills keep their `de-legis` keys and stored pages.
