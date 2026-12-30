# 0956 Alerts for new state lobbying filings

- Date: 2026-12-26
- Task: K-1098
- Amends: decision 0845 (who records lobbying news), 0861 ("No events" for the state loaders), 0933
  ("neither do state lobbying reports outside Washington")

## Context

The state loaders recorded no event, so a follower of an organization or lobbyist, and an alert on a
bill, heard only of Washington and federal filings (decision 0911). The state sources are snapshots:
a run reads a whole list or year and compares it with the stored rows. Loads of history, reloads,
parser changes and corrections all look like new rows unless something says otherwise.

## Decision

1. **Opt-in for a run.** Only the crontab lines pass `--scheduled`. A run without it records
   nothing: a first load, a reload, any run by hand. Nothing is inferred from the run's kind.
2. **A slice's stamp.** A scheduled run keeps `alerts`, the loader's `VERSION`, and `size`, the row
   count, beside each slice's digest. A state with no stamp anywhere is in its first scheduled run
   and silent. A slice stamped with another version, or with none, is silent once. A slice never
   read, in a state that has stamps, may alert.
3. **News is a row not stored before** that:
   - replaces nothing: its filing (`State.filing`) lost no row and changed none; a periodic report
     added to a filing already stored is an amendment; and no row of the same period, and the same
     filer or organization, left the source in the same read (a corrected name);
   - is for the current period. A period of `n` months counts until the next period of `n` months is
     due: 15 days after a month, 45 after anything longer. A yearly one (over six months, or a
     filing to 31 December with no amount and no bill) counts in its own year and the next.
   Changed rows, rows that come back and links made later record nothing.

   **Iowa is the exception** (`entry_filings`). Its row (lobbyist, client, month) is our grouping; at
   the source each declaration is a filing of its own, and 2025 had 41,446 bill entries in 5,957
   rows. So an entry new in a stored row, or a changed position on a bill, is news under every other
   guard here, and only those entries are: the rest of the row is not. An entry the loader cannot
   vouch for (a later line of the list may be about it and cannot be read) is not news, nor is one it
   keeps from before. The stored positions are read for the changed rows only, by source key. A
   study bill alerts its organization and no bill. A declaration removed at the source, so that an
   earlier position of the same month shows again, reads as a changed position. Colorado's bill added
   to a stored month is a changed monthly report and stays silent.
4. **One event a day.** `org.filing` once per organization (or filer, where no organization is known)
   per place per day, keyed `state:<day>` in the place's time zone. The bills the organization had
   never named are in the same event (`billIds`), so a follower of both kinds gets one alert: the
   matcher offers it as "New lobbying filing" and "Newly named bill". State loads therefore write no
   separate `org.bill` event. `lobbying.reported` is once per bill per day, as in decision 0911, with
   organizations only and a position only where the stored row states one. A person in two
   workspaces gets the lines that the delivering workspace's rules ask for, not the other's. A later run that day
   extends both. A lobbyist's follower hears of filings only, as in decision 0845: the day's bills
   may be another lobbyist's.
5. **Stopped runs.** The news rows, their bill links and their events are written in one transaction,
   before the slice's other batches. A run stopped before it repeats all of it, because the rows are
   not stored; one stopped after it finds the rows unchanged. The stamp saved with the slice's cleared
   digest keeps a slice that may alert alerting. The relink at the end of the run rewrites the links'
   evidence. A run of a state with stamps is "live" even when a stopped run has cleared its only
   digest.
6. **Too many is none.** A run records no more events once its rows with news pass the larger of
   1,000 and two thirds of the state's largest stored slice. A slice published once, whole
   (`whole_slices`, North Carolina), is held to the larger of 1,000 and 1.25 times it. A slice the
   schedule never parsed has its stored rows counted once (by the period index), so that a new year
   is measured against the old ones.

   Production on 2026-12-26, rows of 2025 and the largest single period, against the limit that the
   2025 rows give (a slice can be longer than a year, which only raises it):

   | Place | Rows of 2025 | Largest period | Limit |
   | --- | --- | --- | --- |
   | ca | 21,670 | 5,500 | 14,446 |
   | co | 31,513 | 3,817 | 21,008 |
   | ct | 588 | 551 | 1,000 |
   | ia | 6,832 | 394 | 4,554 |
   | il | 4,025 | 4,025 (a year, arrives over weeks) | 2,683 |
   | md | 5,844 | 4,657 (a year, over weeks) | 3,896 |
   | nc | 4,829 | 4,829 (published once, whole) | 6,036 |
   | nv | 6,613 | 5,241 (a session, over weeks) | 4,408 |
   | ny | 11,588 | 5,720 | 7,725 |
   | oh | 17,319 | 6,210 | 11,546 |
   | or | 9,728 | 3,805 | 6,485 |
   | sd | 826 | 826 | 1,000 |
   | tn | 3,467 | 3,044 (a year, over weeks) | 2,311 or more: its one slice holds every year |
   | tx | 10,513 | 1,649 | 7,008 |

   One read brings at most what was published since the last one, which for every place above but
   North Carolina is a part of its largest period. In Illinois, Maryland and Nevada the limit is
   below the largest period: a run that did find more new rows than that would record none and count
   `alerts_over_limit`. Nebraska, Louisiana, Idaho, Alabama and Kentucky were not checked: no
   production sizes were at hand.

   At most one publication alerts these many organizations: ca 4,228, ny 4,009, il 2,564, oh 1,731,
   md 1,702, co 1,689, nc 1,448, nv 1,426, or 1,264. The events go in one transaction with their
   rows, so they are written in sets. The day events go 500 rows to a statement, each row through
   `core.record_follow_event`, then one read (locked, in the same order) of only the refused rows and
   one update of only those that change. The bill events and their jobs go the same way through
   `core.record_event()`; the PDC and LDA polls share that writer. For 4,300 organizations with three
   bills each on 2,000 bills, on a local Postgres 17:

   | | Statements | `record()` and commit |
   | --- | --- | --- |
   | One row at a time (before) | 12,306 | 4.5 s |
   | In sets | 21 | 0.7 s |

   At 23 to 40 ms a round trip from the worker to the database, the first was 5 to 8 minutes in one
   open transaction and the second is about a second of round trips. A test holds the count to one
   more statement of a kind per 500 rows. On tables of 300,000 and 400,000 rows the two reads use
   the unique keys: 4 ms for 500 bill events, 9 ms for 500 day events.
7. **A new state's loader needs no change.** It gives `Report` rows with the period's first and last
   day, `bills`, amounts and `positions` as the source states them, a module `VERSION`, and `filing`
   where several rows are one filing. Its crontab line passes `--scheduled` (a test requires it), and
   an entry in `LOBBYING_PLACES` (`apps/web/lib/follow/kinds.ts`) words its note on the follow page.
8. **The follow page** says for each place of the organization or lobbyist how often it is read and
   what its source gives. "Newly named bill" is offered only where a source names bills. Kentucky,
   whose schedule is off, sends none and says so.

9. **The page has the filing at once.** An alert's link opens pages made from the rollups, and a
   load rolls its place up at most once in 20 hours (`rollups.MIN_HOURS`). So a run that wrote rows
   or links now rolls that place up as soon as it ends (`min_hours=0`, as `lobby_poll` does), and a
   run that wrote nothing keeps the 20 hours. The write leaves `rollup_owed` in the loader's cursor
   before the first row, or in the links' own commit. It goes only when a rollup of the place has
   finished, so after a failed or stopped rollup, or one refused because another is running, the
   next run rolls up without waiting, though it writes nothing.

   **The gap.** The dispatcher can match an event before the rollup ends: the events commit with
   their rows, and the rest of the load and the rollup come after. In it the organization's page
   lacks the new filing and shows its old totals and read time, an organization with no earlier
   lobbying shows none, a bill's lobbying section lacks the organization, and a new lobbyist's page
   is "not found". It lasts the rest of the load plus the rollup, usually minutes. Production's
   rollup after a small change (2026-12-23 to 26): Colorado 101 s (32 organizations, 49 bills, 249
   rows; slowest statement 10.5 s), Texas 19 s, Idaho 60 s, Washington 54 to 65 s; California and New
   York to be measured. A first, whole one: New York 348 s, Ohio 134 s, California about 2 min, Iowa
   118 s. If the rollup fails or is stopped, the gap lasts until the next rollup of that place: the
   next scheduled run (a day or a week), or sooner when another source's rollup takes up a finished
   load that none has read.

   **Cost.** The state lines of the crontab are daily (Colorado, Illinois, Texas, New York, Iowa) or
   weekly (the others), so scheduled runs are normally 24 hours or more apart and already rolled up.
   The change adds a rollup only when a run follows another within 20 hours: a load by hand, or a
   start that waited long for the shared lock.

10. **Names are shown in normal case** by the one helper, `nameCase` (K-1049): the Connections panel
   and explorer, search, organization and lobbyist pages, the follow page, in-app alerts and the MCP
   and assistant reads. Stored names, keys and matching do not change. Email and Slack keep the stored
   form: the helper is the web app's, and the worker would need a second one. Grouped assistant
   results keep it too, so two spellings stay two rows.
11. **The panel's skeleton wraps the stored positions.** The bill page's read also takes the top
   five organizations' positions, so the panel is as tall while it loads as after.

## Consequence

- Colorado misses some news by design: a bill added to a month already reported is a changed
  report. A lobbyist who drops one client and takes another in the same period, in one read,
  is read as a corrected name.
- A lobbyist who files for an organization after that day's event was matched is named in it, but a
  follower of only that lobbyist gets no alert.
- Loading a year for the first time under a state that already alerts is held back only by the period
  rule and the limit of point 6.

### The new reads

`EXPLAIN (ANALYZE, BUFFERS)` on a local Postgres 17 with 100,000 organizations and bills, about
1.2 million bill links and 200,000 follow events. They run only for a slice with news rows; the
stored rows are those the slice already read, with two more columns. Iowa adds one read of the
changed rows by `lobby_reports_source_key_key` (1.2 ms for 200 of 4,300 rows).

| Query | Time | Buffers hit / read | Plan |
| --- | --- | --- | --- |
| Bills of 50 new rows | 0.26 ms | 145 / 7 | `bills_base_number` |
| Names of 50 organizations | 0.11 ms | 191 / 0 | `orgs_pkey` |
| Which of 50 (organization, bill) pairs were named | 0.34 ms | 65 / 85 | index only, `lobby_bill_links_pkey` |
| The day's event to extend | 0.04 ms | 2 / 4 | `follow_events`' unique key |
| The place's day | 0.26 ms | 1 / 0 | one row of `jurisdictions` |

The follow page adds one read for an organization: its places from `core.lobby_org_periods`, by the
primary key.
