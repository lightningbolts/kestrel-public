# 0429 Bill text for the states stuck near zero

## Context

The completeness audit of 2026-12-01 found eight jurisdictions whose current-session bills almost
never had extracted text (`core.bill_versions.text_sha256`), though most states were at 97 to
100%: Colorado 6%, Connecticut 5%, Indiana 0%, D.C. 0%, Oklahoma 1%, Tennessee 0%, Puerto Rico 0%,
and Montana 16% of the 56% of bills with a version. K-358 looked for each cause, without reading
production: the code, the archbox run logs, and one request each to the official hosts on
2026-12-01 with the Kestrel User-Agent (robots.txt first, then at most one document).

## Decision

| State | Cause | Result |
| --- | --- | --- |
| Connecticut | `www.cga.ct.gov` sends its leaf certificate (`*.cga.ct.gov`, issued 2025-12-16) without the Go Daddy Secure Certificate Authority - G2 intermediate. Python does not fetch a missing intermediate, so every fetch failed with "unable to get local issuer certificate". The listing run (`text.listings`, decision 0319) listed 14,104 of 14,857 versions on the FTP mirror each hour and fetched none (`failed` 400 to 2,600 a run). | **Fixed.** `tls.py` verifies `www.cga.ct.gov` and `cga.ct.gov` against the system roots plus that intermediate (valid to 2031-05-03, from the leaf's Authority Information Access URL), as decision 0188 did for ilga.gov. The chain must still end at a system root. robots.txt allows `/<year>/tob/`. |
| Montana | Montana's PDFs print a margin number on blank lines (`   3`). The line reader (`pdf_lines._numbered_lines`) accepts only the next number in sequence with text after it, so the first blank line ended the page: each version stored one or two lines ("HOUSE BILL NO. 135 / INTRODUCED BY ..."). The documents themselves fetch (`docs.legmt.gov/download-ticket`, robots.txt `Crawl-delay: 10`). | **Fixed.** A margin number alone on its line is a blank printed line: the count goes on, the next line starts a paragraph, and no printed line is stored for it. A lone `1` is taken back when a line 1 with text follows, so a page number above the text is never a line. Of the 85 PDFs among the test fixtures, only the Montana one reads differently. The texts already stored are read again from their stored payloads by `text.reread` (below). |
| Indiana | The adapter's version URL, `https://iga.in.gov/pdf-documents/<GA>/<year>/<chamber>/bills/<bill>/<print>.pdf`, answers HTTP 200 with the site's 691-byte HTML page (CloudFront "Error from cloudfront", served for every missing path, robots.txt included), not a PDF. The text job fails it for good: "an HTML page, not the application/pdf it lists". | **Not fixed.** The version documents are reachable only through the keyed API (`api.iga.in.gov`, decisions 0045 and 0076). Fetching them with `INDIANA_API_KEY` needs the key on the text workers, a settings change outside this task (follow-up). |
| D.C. | `lims.dccouncil.gov/robots.txt` is `User-agent: *` / `Disallow: /` (decisions 0045 and 0149), unchanged on 2026-12-01. | **Blocked** by robots.txt (rule 12). |
| Oklahoma | `www.oklegislature.gov/robots.txt` disallows `/`, `/cf_pdf/` and `/*.pdf$` for every crawler (decisions 0301 and 0392). `webserver1.lsb.state.ok.us`, the older document host, serves the same file. | **Blocked** by robots.txt. |
| Tennessee | `capitol.tn.gov`, `www.capitol.tn.gov` and `wapp.capitol.tn.gov` allow only named search crawlers and end `User-agent: *` / `Disallow: /` (decision 0420), unchanged on 2026-12-01. | **Blocked** by robots.txt. |
| Puerto Rico | SUTRA lists its documents under `/SutraFiles/*` and `/SutraFilesGen/*`, which robots.txt disallows (K-150, decision 0314). | **Blocked** by robots.txt. |
| Colorado | The bill page lists each version only as `/bill_files/<id>/download`, which robots.txt disallows with the amendment, committee report and session law downloads (decisions 0257 and 0314). The page has no other copy of the text. | **Blocked** by robots.txt. |

No fetch code changes for a blocked host: the polite client already refuses those paths, and the
pages already say the text cannot be loaded (decision 0392).

**Queueing.** The scheduled backlog (`text.backfill --backlog`, decision 0221) already queues every
text-less version at its tier; `--jurisdiction` now limits it to one jurisdiction, with the same
tiers (6, 7, 8), the same per-site cap and the same skips (an open job, a dead job, an unreachable
host). A second run queues nothing while the jobs are open. Connecticut needs no queueing: its
listing run reads every Connecticut version with no text each hour, dead jobs included.

**Reading stored payloads again.** `python -m kestrel_ingest.text.reread --jurisdiction <st>
[--limit N] [--dry-run]` reads each stored PDF payload of the jurisdiction's live versions with
text (not OCR) and publishes a text that differs with `replace`, through the fleet's writer. A
parser fix thus never forces a new crawl (rule 3), a text that comes out the same writes nothing
(rule 4), and no event or delivery is written (rule 5). It is a manual command, not scheduled.

## Consequence

- Connecticut's hourly listing run fetches its 14,857 versions at one request a second, a few
  thousand a run, so the state fills within a day of the deploy.
- Montana's stored texts become whole after one `text.reread --jurisdiction mt`; its versions with
  no text are fetched at the site's 10-second crawl delay, about 360 an hour.
- Indiana stays near zero until the text workers may fetch through the keyed API. Colorado, D.C.,
  Oklahoma, Tennessee and Puerto Rico stay at their current share unless a legislature gives
  permission or another free source allows our use (rule 1); their pages link to the official text.
- Tennessee's text hosts are not in `UNREACHABLE_HOSTS` or the web app's `BLOCKED_SITES`, so the
  backlog still queues their jobs, which die on robots.txt without a document request. Listing them
  in both, so nothing is queued and the page says so at once, is a follow-up (the web file is
  outside this task).
