# 0420 Tennessee co-prime sponsors: the General Assembly's bill pages are closed to us

- Date: 2026-12-01
- Task: K-349. Confirms the robots.txt finding of decision 0381.

## Context

Every 114th General Assembly bill in production (9,092) stores one primary sponsor, because the
Open States dump lists one (decision 0381). The official bill page
(`https://wapp.capitol.tn.gov/apps/BillInfo/Default.aspx?BillNumber=HB0001&GA=114`) shows the
prime sponsor and a "Co-Prime Sponsors" list. K-349 asked for a sponsor-only adapter
(`adapters/tn_capitol/`) that reads that page, provided `robots.txt` allows it.

On 2026-12-01 the `robots.txt` of `wapp.capitol.tn.gov`, `www.capitol.tn.gov` and
`capitol.tn.gov` (one request each, with the Kestrel User-Agent) is the same file. It allows only
SiteimproveBot, Googlebot, Googlebot-Image, Bingbot, Slurp, DuckDuckBot, ia_archiver and
archive.org_bot, and ends:

```
User-agent: *
Disallow: /
```

## Decision

- No Tennessee bill page is read, and no fixture is recorded from it (rule 12, rule 14: a fixture
  is fetched from the live source too). The `tn_capitol` adapter is not built. Pretending to be
  one of the allowed crawlers is not an option.
- Tennessee keeps the one primary sponsor per bill that the Open States dump gives (decisions
  0379 and 0381). The district map's sponsor-based score keeps treating the Tennessee chambers as
  it does today.
- K-349 stays open, marked blocked.

## Consequence

The task can go ahead only with one of these, each the owner's call:

1. Written permission from the Tennessee General Assembly (its webmaster or Office of Legislative
   Information Services) for the Kestrel User-Agent to read `/apps/BillInfo/` at 1 request per
   second. The adapter in the K-349 brief then needs no other change.
2. Another free source that lists Tennessee's co-prime sponsors and allows our use (rule 1,
   decisions 0045 and 0369). None is checked here; a later task would check one's terms,
   `robots.txt` and coverage before any code.
