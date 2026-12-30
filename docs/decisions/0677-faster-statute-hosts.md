# 0677 Faster pacing for state code sites with no Crawl-delay

- Date: 2026-12-08
- Task: K-678
- Builds on: decisions 0327 (approved host rates), 0365 (shared pacing and keep-alive), 0660
  (the parallel statute fetch), K-677 (each state fetches on its own)

## Context

Rule 12 defaults every host to 1 request a second. The state codes that publish one page per
section (Montana, Louisiana, Rhode Island, Kansas, Hawaii, and others) take 5 to 12 hours each
at that pace, and the statute fetch fetched each host with one thread, so a host's pace was also
capped by its response time (0.2 to 0.5 seconds).

On 2026-12-08 the owner asked for every code to be finished sooner and approved, in chat,
raising the per-host rate above 1 a second wherever the site's robots.txt sets no limit.

Checked on 2026-12-08: mca.legmt.gov, legis.la.gov, webserver.rilegislature.gov,
apps.legislature.ky.gov, mgaleg.maryland.gov and wyoleg.gov answer 404 for robots.txt;
www.ksrevisor.gov, data.capitol.hawaii.gov, malegislature.gov, docs.legis.wisconsin.gov,
www.oregonlegislature.gov and www.akleg.gov have a robots.txt with no Crawl-delay and no rule
against the paths the adapters read. www.azleg.gov (120 s), law.lis.virginia.gov (10 s),
www.ilga.gov (10 s), legislature.vermont.gov (30 s) and gc.nh.gov (11 s) set a Crawl-delay and
keep it.

## Decision

- Those twelve hosts get 4 requests a second in `HOST_RATES`, the total across every process and
  machine that shares the pacing. A robots.txt Crawl-delay still wins, and
  `KESTREL_HOST_RATES` can still only lower a rate.
- In the statute fetch (`parallel.fetch_all`), a host with an approved rate above 1 a second gets
  up to `MAX_LANES` (3) threads, each taking every third unit, so the rate is not capped by the
  response time. The shared pacing spaces every request, so the threads together never pass the
  approved rate. Three stays under the NY Senate API's limit of 4 requests at once (decision 0327).
- The rate applies to every Kestrel fetch from these hosts, not only statutes.

## Consequence

The per-section codes fetch in about a quarter of the time. If a site answers 429 or 503, or
asks us to slow down, take it out of `HOST_RATES`.

**Amended 2026-12-09 (decision 0680):** www.akleg.gov answered 429 at 4/s and is back to 1 request a second.

**Amended 2026-12-09 (K-688):** wyoleg.gov answered many whole-title PDF requests at 4/s with a 200 "Failed to load page" error page, and is back to 1 request a second.

**Amended 2026-12-09 (K-690):** data.capitol.hawaii.gov reset or refused 106 of its connections at 4/s and is back to 1 request a second.
