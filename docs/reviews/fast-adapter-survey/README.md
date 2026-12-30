# Fast-adapter source survey (decision 0149)

These notes back `docs/decisions/0149-fast-adapter-survey.md`. One file per region, plus Congress, written on 2026-11-26. Below is the brief each survey pass followed.

## Brief

Kestrel tracks state legislatures for lobbyists. Today most states come from the Open States
scrapers, which re-crawl the whole state every run (about 6 h freshness). We want "fast
adapters" per state: our own poller of the legislature's OFFICIAL free source that finds what
changed (bill actions, new bills, new versions, hearings, roll calls) within minutes.
Washington already has one: it polls a SOAP service with `GetLegislativeStatusChangesByDateRange`
(a change list), then fetches ~6 requests per changed bill.

Hard constraints the adapter must meet (so judge sources against them):
- Free and official: the legislature's own site/feed (or a body it runs). No paid or
  third-party aggregator (no LegiScan, no Open States API, no FastDemocracy). An API key is OK
  ONLY if the legislature itself issues it free to anyone who asks (note it as "legislature key").
- robots.txt must allow the paths we'd use, for a generic agent `Kestrel/<version>`.
- At most 1 request per second per host. So a source with a change list costs (list
  requests + N changed bills x requests per bill) seconds per poll; a source with no change
  list costs a full re-crawl (bills x requests per bill) seconds.

## Your job, per jurisdiction

Use WebSearch and WebFetch. Be polite: fetch each site's robots.txt once and only a few pages
per site. Do not crawl. Prefer facts you saw in the last fetch over memory; mark anything from
memory as "(unverified)".

For each jurisdiction, find:
1. **Sources.** Official free machine-readable or scrapeable sources, each with its URL:
   - change list / "recently updated" / "bills acted on today" / daily actions / daily
     journal or calendar
   - RSS or Atom feeds (per bill, per committee, or site-wide actions)
   - bulk downloads (FTP, zip, XML/JSON/CSV dumps) and how often they refresh
   - an API (keyless, or a legislature-issued free key)
   - per-bill page or per-bill XML/JSON (the fallback)
   - roll call / vote pages or PDFs and where they are listed
2. **Posting speed.** How fast actions and roll calls appear (same minute / same hour / same day /
   next day / days). Cite evidence if you can (e.g. timestamps on the page, a "last updated"
   field, docs). Say "unknown" if you can't tell.
3. **robots.txt.** Paste the relevant lines (User-agent * rules and any Disallow that touches the
   paths above, plus Crawl-delay). Say whether the paths we'd need are allowed.
4. **Request cost at 1 req/s.** Estimate: requests per poll for change discovery, requests per
   changed bill, and roughly how many bills a session has (e.g. ~5,000). Give the poll time for
   a quiet poll and for a burst of 100 changed bills. If there is no change list, give the full
   re-crawl time.
5. **Achievable freshness.** Your estimate, e.g. "5 min", "15 min", "1 h", "daily (bulk file)".
6. **Ease (1-5).** 5 = documented API or bulk file with a change feed; 1 = scraping HTML/PDFs
   with no change list, JS-only site, or robots blocks it. One line on why.
7. **Session calendar.** Annual or biennial; usual months in session; full-time or part-time.
8. **Notes / blockers.** Cloudflare or bot walls, JS-rendered pages, PDF-only votes, etc.

Already built (don't redo, but say if their source also carries bill actions): roll-call vote
adapters for AR (arkleg.state.ar.us), MA (malegislature.gov), MN (House and Senate sites),
NJ (njleg.state.nj.us), VT (legislature.vermont.gov).

## Output

Write ONE markdown file at the path your prompt gives, one `## XX State name` section per
jurisdiction, with the 8 numbered items as bullet lists. End with a short `## Summary table`:
| Code | Best source | Change list? | Actions lag | Votes lag | robots OK? | Freshness | Ease |
Keep each state section under ~40 lines. Your final reply to me: just the file path plus one
line per jurisdiction (code, freshness, ease).
