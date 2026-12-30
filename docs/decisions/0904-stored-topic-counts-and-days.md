# 0904 A topic's total and newest days are stored, and its list reads only those days

- Date: 2026-12-23
- Task: K-1033. Builds on decisions 0066 (topics), 0148 and 0659 (stored counts), 0284 (count, then sort or walk), 0288 (warmer), and 0888 (rows do not wait for a total).

## Context

The first visit to `/bills?topic=agriculture` after a deploy took 5.6 s, and labor 5.8 s. Three reads
ran: a count to 2,001, the page's rows, and the full count at the same time as the rows. The rows
walked `bills_list_latest` and tested each bill's search text (about 1,300 blocks). The full count
read about 5,300 blocks from disk and competed with them.

## Decision

1. `ml.bill_topic_counts` holds one row per topic and legislature: the topic's words when counted, its
   live bills without appointments, and the last-action days of its 64 newest bills. The dashboards
   job writes it with the legislature's other bill counts. A row whose words differ from the web's
   words today is not used, so changing a topic's words never shows an old total.
2. A list of one topic, with or without legislatures, takes its total from these rows, plus a live
   count of any legislature with bills and no row.
3. The first page of a topic across every legislature reads only bills whose last action is on or
   after the stored day that held 61 of the topic's bills. Postgres combines `bills_search` with
   `bills_count_by_date`, then sorts the few that match both. A bill that acted since the count is
   newer, so it is in the range. A full page from that range is therefore the exact newest page.
   When removals leave fewer than a page, the list walks or sorts as before.
4. In other orders, a topic with more than 2,000 stored bills skips the count to 2,001. A later page
   is always counted from its cursor, because the stored count says nothing about what is left. A
   rare topic, a small database, or an uncounted one still counts first.
   The stored days are used only when every legislature with bills is counted: until then, one old
   legislature's days could make the first page read years of every other's bills.
5. The total of any list with a topic starts after its rows are read.
6. The deploy script and the warmer open the 22 topic pages. The warmer opens them last in each
   30-minute run: entries last an hour, and a page opened once an hour would sit on that limit. This
   adds 22 requests to about 220, still one a second.

## Why days and not stored bill ids

Stored ids would also make a cheap page, but up to an hour old, and decision 0148 promises that the
bill rows are always live. Stored days only bound the search, so an old count costs time, never a
wrong row.

## Why not per session

A row per session would be about six times as many or more, scattered over the table, for each
national total to read. One session of one legislature is still counted live.

## Consequence

- Measured with `explain (analyze, buffers)` on 1.36 million seeded bills in 53 legislatures
  (`random_page_cost` 1.1, `work_mem` 5 MB): all 22 topics read 19,654 blocks for their rows and
  totals, down from 1,814,209. The table is below. The seeded words and dates are made up, so
  production's numbers will differ.
- For a common topic Postgres reads the date index and tests each bill since the stored day. That can
  read a few hundred blocks more than the walk for the rows alone (education: 1,061 against 636), and
  far fewer once the skipped count is included.
- The job tests every bill of a recounted legislature against the 22 topics: 14 s for all 53 on the
  same data, 1.9 s for one with 170,000 bills. It runs only for a legislature the job recounts anyway.
- A stored total can lag the bills by up to one dashboards run, as decision 0148 accepts.
- Until the job's first run after the deploy, topic lists read as before, except that the total waits
  for the rows.
- The four topic lists (web, dashboards job, warmer, deploy script) are compared by tests.

## Blocks and times, first visit

| Topic | Bills | Before: count to 2,001 + rows + total | After: rows + total |
| --- | --- | --- | --- |
| agriculture | 39,410 | 47,020 blocks, 4,135 ms | 351 blocks, 7 ms |
| behavioral-health | 45,347 | 52,076 blocks, 2,361 ms | 340 blocks, 10 ms |
| budget | 117,473 | 122,235 blocks, 7,391 ms | 1,118 blocks, 2 ms |
| business | 103,616 | 115,628 blocks, 6,473 ms | 1,304 blocks, 3 ms |
| children | 104,059 | 116,202 blocks, 4,870 ms | 1,118 blocks, 3 ms |
| civil-rights | 39,272 | 46,555 blocks, 1,064 ms | 338 blocks, 6 ms |
| crime | 156,708 | 139,355 blocks, 2,501 ms | 1,120 blocks, 2 ms |
| education | 183,004 | 150,815 blocks, 2,208 ms | 1,118 blocks, 2 ms |
| elections | 65,483 | 68,054 blocks, 730 ms | 1,464 blocks, 3 ms |
| energy | 51,909 | 57,578 blocks, 548 ms | 352 blocks, 9 ms |
| environment | 64,973 | 67,780 blocks, 775 ms | 1,633 blocks, 3 ms |
| firearms | 19,600 | 30,995 blocks, 349 ms | 322 blocks, 5 ms |
| health | 169,785 | 145,618 blocks, 1,943 ms | 1,118 blocks, 2 ms |
| housing | 45,181 | 51,548 blocks, 485 ms | 1,633 blocks, 3 ms |
| immigration | 10,214 | 24,200 blocks, 241 ms | 327 blocks, 3 ms |
| insurance | 59,045 | 100,673 blocks, 590 ms | 1,633 blocks, 2 ms |
| labor | 104,244 | 116,171 blocks, 1,106 ms | 1,120 blocks, 2 ms |
| taxes | 130,287 | 127,690 blocks, 859 ms | 1,118 blocks, 2 ms |
| technology | 39,233 | 46,635 blocks, 401 ms | 361 blocks, 8 ms |
| transportation | 117,517 | 122,111 blocks, 878 ms | 1,118 blocks, 3 ms |
| tribal | 7,837 | 18,770 blocks, 57 ms | 315 blocks, 4 ms |
| veterans | 39,113 | 46,500 blocks, 315 ms | 333 blocks, 6 ms |
