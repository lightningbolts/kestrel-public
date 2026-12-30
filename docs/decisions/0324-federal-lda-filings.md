# 0324 Federal lobbying filings from LDA.gov, anonymously

- Date: 2026-11-28
- Task: K-246

## Context

On 2026-11-29 the owner approved federal Lobbying Disclosure Act data as a priority source: LD-1 registrations and LD-2 quarterly reports. The task named lda.senate.gov. That host now answers every request, `robots.txt` included, with a 503 "Site Under Maintenance" page. The House Clerk's disclosure site says "We've Moved!". Both chambers' filings are now on **LDA.gov**, run by the Senate Office of Public Records, with the same REST API under `https://lda.gov/api/v1/`.

What we checked on 2026-11-28:

- **robots.txt** (`https://lda.gov/robots.txt`) allows everything, `/api/v1/` included. It sets `Crawl-delay: 4` and says why: anonymous clients may make 15 requests a minute, and clients with a registered API key may make 120.
- **Terms of service** (`/api/tos/`) allow anonymous use with no sign-up. They require two things. A user cites the date the data was retrieved. A user states that the "Senate Office of Public Records cannot vouch for the data or analyses derived from these data after the data have been retrieved from LDA.gov". They forbid modifying content and still citing LDA.gov, and they forbid using the Senate seal. They do not limit secondary use.
- **Bulk downloads:** none exist apart from the API. The site's "Download" link is the API itself, and the old Senate quarterly XML zips are gone with lda.senate.gov.
- **Anonymous access works.** Without a key, `filings/` returns full filings: registrant, client, income or expenses, and lobbying activities with issue code, description, lobbyists, covered positions, and houses and agencies contacted. Pages hold at most 25 filings (a larger `page_size` is ignored). `ordering=dt_posted` and `filing_dt_posted_after` (a full timestamp) work.
- **Volume:** 95,314 filings for 2023, 96,965 for 2024, 109,235 for 2025, and 84,116 for 2026 so far. That is about 15,500 pages for the last two Congresses.
- **A filter on a related field repeats filings.** For example, `filing_specific_lobbying_issues` gave 25 rows for 7 filings. Its paging cannot be trusted, so we never use it.

## Decision

1. **Anonymous API only, at 4.2 seconds a request.** This stays under the anonymous limit with a margin. We use no key: the task says keyless, and rule 1's exception for legislature-issued keys (decision 0045) is not needed. A 429 or 5xx answer is stored, waits 60 seconds, and is retried up to 3 times. `PoliteClient` reads the Crawl-delay itself. Host pacing is shared through the database (decision 0079), so a second process never doubles the rate.
2. **Every page is stored before it is parsed** (rule 3): one `ingest.raw_objects` row per page, source `lda-gov`.
3. **Backfill, then live, each its own run.**
   - The backfill reads `filings/?filing_year=Y&ordering=dt_posted` page by page for each year of the current Congress and the one before it (2023 to 2026 now; it adds the new year as the Congress turns). It resumes from the cursor's last page.
   - Posting order is stable for paging. A filing posted later, an amendment included, lands at the end of its year's list.
   - The live read takes `filing_dt_posted_after` = the newest posting seen, less an hour of overlap.
   - The first run sets that starting point to the moment it starts. The backfill covers everything before it, and the live read covers everything after.
   - The worker runs the job hourly at 19 past (with a lock) and gives the backfill 54 minutes of each hour. The backfill takes about 17 hours. After it, an hourly run costs a few requests, which is more often than the daily check the task asked for and still cheap.
4. **Rule 4.**
   - Each filing, registrant, client, and lobbyist has a content hash. An unchanged filing writes nothing.
   - A changed filing rewrites its activities, lobbyists, and bill mentions.
   - `core.lobby_reports` and `core.lobby_bill_links` are updated only when a value differs.
5. **No events.**
   - No event kind exists for lobbying, and the spec defines no lobbying alert. So neither the backfill nor the live read writes events or deliveries, and rule 5 holds.
   - A "new lobbying on your bill" alert would need a spec change and a new `bill_events` kind. That is a follow-up for the owner to decide.
6. **Tables.**
   - We reuse `core.lobby_reports` and `core.lobby_bill_links` unchanged, so that federal lobbying shows next to bills the same way PDC reports do (K-245). In `core.lobby_reports`:
     - There is one row per LD-2 report key (registrant, client, year, period), `source_key` `lda:<registrant>:<client>:<year>:<period>`, jurisdiction `us`.
     - The row comes from the key's latest posted filing, so an amendment (2A, 3T, 4@ and so on) replaces the report it amends.
     - `lobbyist_name` is the registrant (the firm, or the organization for a self-filer), `compensation` is income, and `subjects` is the activities' issue codes.
     - Registrations make no report row.
   - K-245 (migration `k245_pdc_lobbying`) adds `content_hash`, `changed_at` and `source_url` to `core.lobby_reports` and backfills them for rows already there. When both have merged, `sync_report` also sets `content_hash`, moves `changed_at` only when the hash changes, and sets `source_url` to the latest filing's `document_url`. The PR that merges second makes that change, rebases its Alembic `down_revision`, and folds the two org normalizers (`kestrel_ingest/orgs.py` and K-245's `kestrel_ingest/lobbying/orgs.py`) into one.
   - The stale-link delete in `core.lobby_bill_links` touches only rows whose evidence source is `lda` and whose bill is a `us` bill. K-245's delete touches only WA bills.
   - `core.lobby_bill_links` gets `via 'report'` for each stored bill the report names, keyed by the client's org. When several registrants report the same bill for one client in one period, `evidence` lists every filing as `{"source": "lda", "filings": [{filing_uuid, registrant, url}]}`.
   - The federal detail goes in new tables (Alembic `k246_lda_filings`):
     - `core.lda_filings` (each LD-1 and LD-2)
     - `core.lda_registrants`, `core.lda_clients` (each LDA client id is one registrant's client), `core.lda_lobbyists`
     - `core.lda_activities` and `core.lda_activity_lobbyists`, with the covered position
     - `core.lda_bill_mentions`
     - `core.lda_issue_codes`, from `/constants/filing/lobbyingactivityissues/`
7. **Lobbyists are named.**
   - Registered lobbyists are named on the public filing by law (2 U.S.C. 1603 and 1604), and spec section 4 already stores a "registered lobbyist or firm" by name in `core.lobby_reports`.
   - Rule 11 covers individuals in testimony records, not registered lobbyists.
   - We store the lobbyist's name and covered position, and never the registrant contact's telephone or address lines.
8. **Bills.**
   - Filers name bills only in the activity's free-text description. `bill_mentions` reads every form we saw: H.R. 1234, HR 1234, H.R.1234, H. Res. 5, S. 1600, S 1600, S.J.Res. 12, and H. Con. Res. 14.
   - It rejects "U.S. 1", "HHS 123", "IRS 990", "FY 2026", "S.Amdt. 22", and "H.R. 1,234".
   - The Congress is the filing year's: a 2025 report names bills of the 119th.
   - A mention is stored even when the bill is not, and each page relinks every unlinked mention whose bill has since arrived.
9. **Organizations by normalized name** (`kestrel_ingest/orgs.py`, shared with K-245).
   - The normalized name is in lower case with accents and punctuation removed and "&" written as "and". It drops a leading "the", trailing legal forms (Inc., LLC, Corp., Co., Ltd., and so on), and anything after f/k/a, formerly, d/b/a, or a/k/a.
   - A name matches an org with that normalized name (following `merged_into`), then an alias.
   - Otherwise a new org is made. A federal client is a real organization, so every client gets an org.
   - If an older org's name is close (trigram similarity of 0.6 or more), the pair waits in `core.org_match_queue` (source `lda`) for a reviewer. A close name is never merged on its own: American Bankers Association and American Bakers Association are two organizations.
10. **Citation.** A page that shows this data must cite LDA.gov with the retrieval date (each row's `raw_object_id` points at the page's fetch time) and carry the Office of Public Records' disclaimer quoted above. No page shows the data yet. The interface task that adds one must include both.

## Consequence

- Federal lobbying arrives within an hour of posting, with every filing since January 2023.
- `core.orgs` grows by every federal client and registrant, about 40,000 organizations, and `core.org_match_queue` collects the close pairs for review.
- Bill links depend on federal bills being stored. On the real sample below, most named bills already are.
- The 17-hour backfill holds the anonymous rate for a day. A registered key (120 a minute) would make it about 2 hours, but it would be a keyed source and needs the owner's approval first.

### Sample run (2026-11-28)

We read 80 real pages, 20 from each of 2023 Q2, 2024 Q3, 2025 Q2 and 2026 Q2, through the real `Loader` into a local database. Three pages answered 404 because they were past the end of a list filtered by quarter. The backfill follows `next` and never asks for those pages.

- Rows: 1,925 filings, 1,922 `lobby_reports` rows (three amendments replaced their originals), 668 registrants, 1,886 clients, 2,476 lobbyists, 4,137 activities, 10,953 activity-lobbyist rows, 3,452 bill mentions of 1,958 distinct bills, 80 raw objects, and 0 events.
- Bill links: we checked the 1,958 named bills against production's `core.bills` (read only). Production holds 1,956 of them (99.9%), and 3,450 of the 3,452 mentions (99.9%). The two misses, S. 6380 and S. 8270 in the 119th, are numbers the Senate has not reached, which most likely means the filer made a typo.
- Org links: production's `core.orgs` is empty, so the first run makes every org. In the sample, 1,886 client ids became 1,777 orgs, and 668 registrants became 668 orgs. 220 names were both a client and a registrant (self-filers), for 2,225 orgs in all. 95 close pairs went to `core.org_match_queue`.
