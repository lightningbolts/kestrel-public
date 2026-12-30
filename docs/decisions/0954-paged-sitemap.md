# 0954 A paged sitemap, built once a day and widened in steps

- Date: 2026-12-26
- Task: K-1141. Replaces the sitemap part of decision 0038. Builds on decisions 0687 (read
  efficiency), 0920 and 0946 (kept reads), 0942 (visit check) and 0951 (outgoing data).

## Context

`/sitemap.xml` listed 23 section pages. Decision 0038 left the rest out until a list could be made
without a query for each request. Google and Bing do crawl the site (about 575 and 125 requests on 26
December), but must find a bill, person or committee through links.

Counted in production on 26 December 2026:

| Kind | Pages | Page size (HTML, a few samples) |
| --- | ---: | ---: |
| Bills of a current session, 48 legislatures | 153,847 | 0.14 MB (H.R. 1, the largest seen: 0.91 MB) |
| of which Congress and Washington | 21,286 | |
| People in office or elected | 8,014 | 0.23 MB |
| Active committees with members on file | 2,971 | 0.55 MB |

## Decision

1. `/sitemap.xml` is an index. `/sitemaps/pages.xml` holds the section pages. The other files are
   `bills-<state>-<n>.xml`, `people-<n>.xml` and `committees-<n>.xml`, 5,000 addresses each. The protocol
   allows 50,000; 5,000 keeps one read well inside the web role's 5-second limit from a cold disk.
2. The list of files, and each file, is a kept read (`lib/kept.ts`) in R2, read again after a day. A
   crawler that opens a file ten times a day costs one statement. If the read fails, the last copy is
   served; with no copy, the file answers 503 with `Retry-After`. A name that is not in the kept list
   of files is a 404 and reads no database.
3. "Current session" is the site's own rule (`currentSession`), with the special sessions under it.
   A state whose next session has opened lists that one, however few bills it has yet.
4. A bill's `lastmod` is its `changed_at`. People and committees have no such column
   (`people.updated_at` is the import's own), so they state no date, rather than a wrong one. Nor does
   the index: a crawler that opens an unchanged file costs one read of R2 and nothing from the database.
5. **Steps.** `SITEMAP_STEP` in `lib/data/sitemap.ts`, raised by one in its own pull request:
   1 bills of Congress and Washington (this change), 2 every legislature's bills, 3 people,
   4 committees, the heaviest pages, last.

## What it costs

**The lists.** Rows and bytes the database sends a day, at about 60 bytes a row, if every file is opened:

| Step | Files | Rows a day | Sent a day | Share of 8 GB |
| --- | ---: | ---: | ---: | ---: |
| 1 | 6 | 21,300 | 1.3 MB | 0.02% |
| 2 | 64 | 154,000 | 9 MB | 0.1% |
| 4 | 67 | 165,000 | 10 MB | 0.1% |

Measured on production: a full file of Congress's bills took 0.9 s and read 22,006 pages, 1,327 of them
from disk. The list of files is counted from an index; for every legislature (step 2) it took 2.6 s and
read 43,833 pages, 4,296 from disk. The most the files can read from disk in a day is the bills table
once, 50,352 pages (0.4 GB), and its indexes. R2 gets at most 68 writes a day.

**The crawling**, which is the real cost. How fast Google and Bing take up a list is theirs to choose, so
this is an estimate. It takes a page's HTML as what the database sends for it, which should be high:
the HTML repeats the data and adds the markup, and some reads are kept.

| Pages opened a day, Google and Bing together | Sent a day | Share of 8 GB |
| ---: | ---: | ---: |
| 700, about today's requests, if all were bills | 0.1 GB | 1% |
| 3,000, likely in the first weeks of step 1 | 0.45 GB | 6% |
| 10,000, a fast take-up of step 2 | 1.5 GB | 19% |
| 50,000, unlikely for a site this new | 7.3 GB | 91% |

Reading each list once, however long it takes: step 1 about 3 GB, step 2 a further 19 GB, people 1.8
GB, committees 1.6 GB. Afterwards only changed bills should be read again. **A re-normalization that moves
`changed_at` for a whole session** (New York's 25,560 bills moved in the last week) tells crawlers all of
them changed, and they may read them all again: 3.7 GB for New York.

Other crawlers read `robots.txt` too. AI crawlers stay at ten drawn pages a minute (decision 0951), so the
list changes which pages they read, not how many. The sitemap's own files are not counted against them.
An unverified scraper is still stopped at bills. People and committees have no such check; that is
another reason they come last.

## Before raising the step

Wait at least a week, then check:

- Supabase's daily outgoing data is under 6 GB, leaving room for the next step.
- Googlebot and Bingbot requests a day in Cloudflare, by path, and few 302, 403, 429 or 5xx answers.
- Before step 2, the count of every legislature's bills (2.6 s on 26 December) is still well under 5 s.
- Search Console and Bing Webmaster Tools read every file without errors.

If a step costs too much, lower the number: the files go at the next deploy. The pages stay known to
Google, which will still slow down as it gets no new dates.

## Consequence

- A new bill is listed within about two days: the files are at most a day old, and so is the list of them.
- Bills are put in order within a file by type and number, so a new bill can move others to the next
  file. Until both files are a day newer, one address may be in both or in neither.
- The search engines reach bills because Cloudflare verifies them (decision 0942). A crawler that only
  says it is Googlebot is sent for a cookie like anyone else.
