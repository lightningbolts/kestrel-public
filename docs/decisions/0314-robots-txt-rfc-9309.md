# 0314 robots.txt read by RFC 9309, and a robots.txt server error means try later

- Date: 2026-11-28
- Task: K-236
- Owner approval: an urgent rule 12 fix, approved by the owner.

## Context

Every Kestrel fetcher read robots.txt with Python 3.12's `urllib.robotparser`. On 2026-11-28
we found in production that it misreads real legislature files, and Kestrel fetched paths the
sites disallow:

1. **A blank line after `User-agent:` ends the record.** www.oklegislature.gov (and
   webserver1.lsb.state.ok.us, which serves the same file) has `User-agent: *`, a blank line,
   then `Disallow: /`. The standard library drops the whole group and allows everything, so
   the text fleet fetched hundreds of Oklahoma PDFs from `/cf_pdf/`, and the Open States
   wrapper let the Oklahoma scraper read the site. Decision 0149 already records Oklahoma as
   blocked.
2. **`*` and `$` are read literally.** leg.colorado.gov has `Disallow: /bill_files/*/download`
   (and the same for amendments, committee reports and session laws). The text fleet fetched
   `/bill_files/110632/download`.
3. **The first matching line wins.** sutra.oslpr.org has `Allow: /` before
   `Disallow: /SutraFiles/*` and `Disallow: /SutraFilesGen/*`. RFC 9309 takes the longest
   match, so the documents are disallowed; the standard library allows them. K-150 had worked
   around this one with a hard-coded list (`text.fetch.disallowed_document`).

The RFC is short and the parts we need are about 150 lines. Protego (BSD-3, pure Python) would
also do it, but adding it means a lockfile change in `services/ingest` and a second install in
the Open States image, whose lock is upstream's. A stdlib-only module needs neither.

## Decision

1. **One reader.** `services/ingest/src/kestrel_ingest/robots.py` reads robots.txt by RFC
   9309 with the standard library only:
   - A group is one or more consecutive `User-agent` lines and the rules after them. Blank
     lines, comments, `Sitemap` and unknown lines end nothing. Rules before any `User-agent`
     line belong to no group.
   - The crawler's product token (`kestrel`) is compared, without regard to case, with each
     group's product tokens (`Kestrel/2.0` names us; `kestrelbot` does not). Every group that
     names us is merged; when none does, every `*` group is merged; with neither, everything
     is allowed.
   - The rule whose pattern has the most octets wins; `Allow` wins a tie. `*` matches any run
     of characters, and a final `$` anchors the end. The path includes the query. An empty
     `Allow` or `Disallow` is no rule. Patterns and paths are compared after percent-encoding
     is made uniform (an encoded unreserved character is decoded, hex is upper case, other
     characters are UTF-8 encoded). `/robots.txt` is always allowed.
   - `Crawl-delay` (not in the RFC) is read from the same groups as the rules, and the longest
     one wins. This keeps decision 0188 (ilga.gov's delay in a second `*` group). It changes
     one case: a file with a group naming Kestrel now takes that group's delay, not a longer
     one from `*`, because the `*` rules no longer apply to us either.
2. **Every fetcher uses it.** `PoliteClient.allowed` (and so the text fleet's `_FleetClient`
   and every fast adapter), `http.crawl_delay`, the backfill `Fetcher`, the Indiana keyed
   client, and the Open States wrapper. The scraper image is built from `infra/openstates`, so
   it carries `infra/openstates/kestrel_robots.py`, a byte-identical copy; a test fails when
   the two differ. Nothing in `services/` imports from `infra/openstates`, so rule 22 holds.
3. **What a robots.txt answer means** (RFC 9309 section 2.3.1):
   - 2xx: the file's rules.
   - 4xx: no robots.txt, everything allowed, as before. The Indiana client and the Open States
     wrapper keep treating 401 and 403 as disallow everything (decision 0076); the backfill
     fetcher keeps its existing 401/403 disallow too.
   - **5xx: everything disallowed for now.** The RFC says an unreachable robots.txt means a
     complete disallow. The polite client raises `RobotsUnavailable`, an `OSError`, so a job
     fails the way a network error does and is tried again later; it is not a permanent
     "robots.txt disallows" failure. The client does not ask the host's robots.txt again for
     `ROBOTS_RETRY_SECONDS` (10 minutes), then asks again. The Indiana client raises the same
     error, the Open States wrapper already stopped the run on a 5xx, and the backfill fetcher
     already disallowed on 5xx.
   - No answer (a timeout, a refused connection): the error propagates as before, so nothing
     is fetched and the job retries. That is the same complete disallow.
4. `ROBOTS_EXCEPTIONS` and `KESTREL_ROBOTS_EXCEPTIONS` are unchanged.
5. `text.fetch.disallowed_document` stays as a no-request shortcut for SUTRA documents; it is
   no longer the only thing that stops them.

## Consequence

- Oklahoma: nothing on www.oklegislature.gov or webserver1.lsb.state.ok.us is fetched except
  the static assets its `Allow` lines name. Text jobs for Oklahoma versions on those hosts fail
  for good with "robots.txt disallows fetching it", and an Open States live run for Oklahoma
  stops at its first request to those hosts. The Oklahoma House floor votes (decision 0178)
  come from former.okhouse.gov, which has no robots.txt, and are not affected.
- Colorado: text jobs for `/bill_files/*/download` fail for good; the fast adapter already
  listed those versions without fetching them (K-122), and decision 0301 already called the
  fiscal notes link-only.
- Puerto Rico: no change in what is fetched; the documents were already refused by the
  hard-coded list.
- Any other host whose robots.txt the standard library misread the same way is now obeyed
  too. Text already stored from a disallowed path stays; deciding whether to remove it is the
  owner's call.
- A host whose robots.txt answers 5xx is no longer fetched while it does.
