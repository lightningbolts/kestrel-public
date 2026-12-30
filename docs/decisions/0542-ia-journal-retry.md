# 0542 Iowa journals that cannot be read are read again, a bounded number of times

- Date: 2026-12-04
- Task: K-490. Adds to decision 0162 (the Iowa fast adapter).

## Context

The Iowa fast adapter reads the House and Senate journal PDFs of the last three days every 30
minutes. From 2026-12-03 its live runs in production ended `partial` 24 times with
`PdfStreamError: Stream has ended unexpectedly` on 91/HJNL and 91/SJNL of 12-02 and 12-03, and 6
runs ended `failed`.

What production showed (read-only):

- **Not a cut-short PDF.** All 24 stored payloads (`ingest.raw_objects`, source
  'ia-legis-journal') are HTTP 200, `text/html`, 7,539 to 7,582 bytes, each with a different
  SHA-256. The one read back from R2 (raw object 1706660) is a JavaScript bot-check page from the
  legislature's web firewall (an obfuscated `eval` script that sets a cookie), not a PDF and not a
  half-written file. pypdf raises exactly "Stream has ended unexpectedly" on it. The same URLs
  fetched from the archbox on 2026-12-04 answered 404 (no journal exists: no floor session met
  those days), and every other journal pass in those two days got the 404 too. The firewall
  answers a few of the requests for files that do not exist with this page instead of the 404.
  Session Daily and the bill pages never got it (all 392 'ia-legis' payloads since 11-20 are the
  real pages).
- **The cursor did not store the bad SHA.** `write_journal` returned False on the parse error,
  so no SHA was kept and the next pass read the URL again. No day stayed partial for good, but
  nothing bounded the retries either: an unreadable journal would make every journal pass
  `partial` until its day left the three-day window (up to 144 passes), and the same broken
  bytes would be stored and parsed on each.
- **A body cut short against its Content-Length** already raises in `http.client`
  (`IncompleteRead`) inside the shared client, before anything is stored. A body with no
  Content-Length that the server closed early would arrive as a 200 and only fail in the parser,
  and pypdf in non-strict mode can sometimes read part of a damaged file.
- **The 6 failed runs were not journal timeouts.** Each failed on its first request, the Session
  Daily fragment (5 KB), with the host's own errors: HTTP 500 twice, HTTP 503 once, "Remote end
  closed connection without response" twice (all within 1 s), and one read timeout after the
  client's 60 s (run 64354, 19:26 UTC on 12-04). The next start, 5 minutes later, succeeded each
  time. None touched a PDF.

## Decision

1. **A journal answer must be a whole PDF before it is parsed.** `%PDF-` within its first 1,024
   bytes and `%%EOF` within its last 2,048 (ISO 32000-1, 7.5.2 and 7.5.5). Otherwise the pass
   records "not a PDF: <media type>, <n> bytes" or "PDF cut short". The payload is still stored
   raw first (rule 3).
2. **An unreadable journal keeps no SHA** (unchanged), and the cursor gets `journal_retry`: per
   URL, the passes in a row it failed, the last reason, and the SHA of the unreadable body. The
   same broken bytes on the next pass are neither stored nor parsed again; a new copy is.
3. **Bounded reporting.** Each failure is a run error that says which attempt it is, up to
   `JOURNAL_ATTEMPTS` (5) passes in a row; the fifth says the runner gives up. After that the URL
   is still fetched on every journal pass (it costs nothing extra: every journal URL of the
   window is fetched each pass anyway), so a good copy is parsed and its roll calls written when
   it appears, but its failures only count (`journals_given_up`) and the run is not partial. A
   404, a good copy, or the day leaving the three-day window clears the entry.
4. **A good copy that appears later** is written as any journal is: in a live run its roll calls
   record events; in a backfill run (no cursor) they record none (rule 5), because the
   committer takes the run's kind.
5. **Fetch errors** (a timeout, a short read, a status other than 200 or 404) count as attempts
   the same way, with nothing stored.
6. **The Session Daily errors: no change.** They are the host's (5xx and dropped connections
   answered within a second, one 60 s timeout in two days), the run fails before it saves
   anything, and the next start 5 minutes later reads the same day again, so nothing is lost. A
   longer timeout would not help a 500, and a retry inside the run would only repeat what the
   next start does. The shared client and its per-host pacing (decision 0079) are unchanged.

## Consequence

The bot-check page now yields one clear run error ("not a PDF: text/html, 7580 bytes (attempt 1
of 5 ...)") and the next pass's 404 clears it, in place of a pypdf error that looked like a
truncated file. A journal that stays unreadable is reported five times, then checked quietly
until a good copy comes or its day ages out. Nothing in production needs a backfill: the next
live run reads the window again.
