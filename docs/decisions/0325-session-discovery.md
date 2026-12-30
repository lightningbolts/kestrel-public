# 0325 Session discovery: a new session starts at its first listed bill

Date: 2026-11-29

Task: K-250. Spec sections 2, 4 and 5; AGENTS.md rules 3, 5, 6 and 7; builds on decisions 0149 (fast adapters) and 0157 (fixtures).

## Context

On November 29, 2026, Texas had 1,738 bills and resolutions prefiled for its 90th Legislature (filing opened November 9), and production had no 90R session. A fast adapter reads only the sessions it finds in `core.sessions`. Open States made those rows, and its metadata is pinned to one scraper commit (`infra/openstates/Dockerfile`), so a new session arrived only when someone moved the pin or added a patch. A bill whose session row is missing fails its commit (`pipeline/commit.py` raises `LookupError`). Several adapters also choose their session by calendar date (January 1, December 1, November 15) rather than by what the source posts.

The spec does not say when a session begins for Kestrel.

## Decision

1. **The source decides.** An adapter learns of the next session from its source's own session list or folders. It creates the session's `core.sessions` row (`fast/sessions.ensure_session`, with `bill_numbering` true and `on conflict do nothing`) once the source lists at least one bill for that session. It does not create the row on a calendar date, and it does not wait for Open States. When Open States already made the row, that row is kept as it is. The adapter's start and end dates come from the state's constitution or statute, and they match the rows Open States makes:
   - Texas: the second Tuesday in January, then 140 days.
   - Kentucky: the first Tuesday after the first Monday in January, ending March 30 in odd years and April 15 in even years.
   - Missouri: the first Wednesday after the first Monday in January, ending May 30.
   - California: the first Monday of December of an even year, ending November 30 two years later.
   - Nevada: the first Monday in February, then 120 days.
2. **Probing is cheap and paced.** An adapter looks for the next session only once the current one has adjourned, because every legislature here takes prefiled bills only after sine die. A session found with no bills is asked about again no sooner than an hour later (`due_probe`, with the probe times kept in the cursor). Texas lists its `/bills` folders at most once an hour. Every probe response that is read is stored raw first (rule 3).
3. **The first read is quiet (rule 5).** A new session's first read is a backfill and writes no events, even inside a live run. In California, a bill of a session that the run created stays quiet when it is retried (`quiet_retry`).
4. **Prefiling sets the pace.** `fast.prefiling` is true for a numbering session that has not started yet but already has bills. The five adapters fixed here poll at the in-session pace while it is true, not once a day. `fast.in_session` itself is unchanged: other adapters run in-session work (live pollers, floor loops) that must not start during prefiling, so each one opts in when its follow-up lands.
5. **Identity is unchanged (rule 6).** A new session is its own row, so HB 1 of 2027 is a different bill from HB 1 of 2025.
6. **Dates misread by a source (K-250's second part).** An Open States action date whose year falls outside the session's own years takes the year written in the action's description, but only when exactly one written date in the description has the same month and day and a year inside the session (`dates.year_from_description`). In every other case the stored date is kept. Production rows from WV, NH, AK and Congress show that the description is often the wrong one, and future dates are often real effective dates.

## Which adapters had the gap (audit of 2026-11-29)

Fixed in K-250:

| Adapter | Gap | Prefiled bills the source lists on 2026-11-29 |
| --- | --- | --- |
| `tx_tlo` | It read only Open States rows, so 90R was never followed | 1,738 in 90R: 1,179 HB, 446 SB, 113 resolutions |
| `ky_lrc` | It followed only a session that had started | 0: the 27rs lists answer 404, because Kentucky no longer takes prefiled bills |
| `mo_legislature` | It moved by calendar year, and a missing row raised an error | 0: the Senate's 2027 list is empty and the House's answers its error page; prefiling opens December 1 |
| `ca_leginfo` | It made the row, but a live run alerted on the new session's first bills | 0: the 2027-28 session convenes December 7 |
| `nv_nelis` | It moved to the next slug on November 15 and never made the row | 302 already stored (Open States made 84) |

Left as follow-ups (K-250 lists them; each needs its own source's list):

- AR, ID, LA, MA, OR and WY read only the `core.sessions` rows.
- SC, IA and KS switch session on January 1.
- GA and MT use the site's own "current" or "active" flag, which moves only when the site moves it.
- MD, NY and UT switch on December 1, and AK switches in January.
- DE and OH have structural gaps of low impact: DE's session list, and OH's start-date filter.
- Open States (`openstates/`) still depends on the pinned scraper metadata for the states that have no fast adapter.

## Consequence

A legislature's prefiled bills reach Kestrel within an hour of the source posting the first one, and they arrive without alerts. The next session's row can come from either writer, and both give the same dates. An adapter that is added later must make its own session rows the same way, through `fast/sessions.py`.
