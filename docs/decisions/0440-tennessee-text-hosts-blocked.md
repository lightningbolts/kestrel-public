# 0440 Tennessee's text hosts are on the blocked lists

## Context

Tennessee's bill text lives on capitol.tn.gov (and its www and wapp hosts), whose robots.txt ends
`User-agent: *` / `Disallow: /` (decision 0420). K-358 (decision 0429) found these hosts were on
neither `ROBOTS_DISALLOWED_HOSTS` (`text/hosts.py`) nor `BLOCKED_SITES`
(`apps/web/lib/blockedSites.ts`), so every live commit and the hourly backlog kept queueing
Tennessee text jobs, and each one failed on robots.txt. K-368 built this together with Indiana's
text through the legislature's API. A real request with the key showed that the API redirects
to the same public address, which serves the site's app shell (not the PDF) to our client. So
the Indiana half waits, and this task ships the Tennessee half alone.

## Decision

`capitol.tn.gov`, `www.capitol.tn.gov` and `wapp.capitol.tn.gov` join `ROBOTS_DISALLOWED_HOSTS`
and the `tn` entry of `BLOCKED_SITES` together. No text job is queued for them and the backlog
queues none. The page says at once, with the existing wording, that the site restricts automated
access, and links the official text. When the text fleet meets such a URL, it now names the
reason (robots.txt or a bot challenge), as the job worker already does.

## Consequence

Tennessee shows no fetched text until the Legislature allows us (the request sent on 2026-12-01
is pending). Tennessee jobs still pending in `ingest.jobs` close with
`python -m kestrel_ingest.text.cleanup` (dry run first). If the Legislature allows Kestrel's
User-Agent, removing the three hosts from both lists restores fetching.
