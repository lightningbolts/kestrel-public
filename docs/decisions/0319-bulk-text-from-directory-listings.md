# 0319 Bill text from official directory listings (Washington, Hawaii, Michigan, Connecticut)

- Date: 2026-11-28
- Task: K-249
- Owner approval: bulk-text adapters for the WA, HI, CT and MI file listings, approved in chat on
  2026-11-29 (Pacific).

## Context

About 345,000 versions wait for text. The text fleet (decisions 0281, 0312, 0313) fetches each
one as a `fetch_text` job when the backlog reaches it, once, and never looks at the file again.
Four legislatures publish their bill documents as plain directory listings, and each line gives
the file's date and size:

| State | Listing | Files fetched from | robots.txt |
| --- | --- | --- | --- |
| Washington | `lawfilesext.leg.wa.gov/Biennium/<yyyy-yy>/Pdf/Bills/<folder>/` (IIS) | same host | none (404): all allowed |
| Hawaii | `data.capitol.hawaii.gov/sessions/session<year>/bills/` (IIS) | same host | `Allow: /` for `*` |
| Michigan | `legislature.mi.gov/documents/<yyyy-yyyy>/<kind>/<chamber>/<pdf>/` (IIS) | same host | none (404): all allowed |
| Connecticut | `ftp.cga.ct.gov/<year>/tob/<h\|s>/pdf/` (FTP LIST, DOS lines) | `www.cga.ct.gov`, same path | the folders are not disallowed |

Checked on 2026-11-28. Connecticut's web folders answer IIS 403.14 (directory browsing off), not
a robots.txt rule, so the listing comes from the FTP mirror the CT adapter already reads
(decision 0259), and the files from the web host, one request each instead of an FTP session's
three paced commands. Hawaii's `www.capitol.hawaii.gov` answers every request with a Cloudflare
challenge; the same paths answer on `data.capitol.hawaii.gov`, the host the HI adapter uses
(decision 0173). No listing in these four states is disallowed, so no state is skipped.

## Decision

`kestrel_ingest.text.listings` runs hourly (`infra/cron/crontab`, minute 40, 50 minutes split
evenly among the states):

1. **Match by path, not by guess.** The run reads the state's current `core.bill_versions` rows
   whose URL is on one of the state's hosts and lists only the folders those URLs sit in. A
   file matches a version when their paths agree without regard to case or percent-encoding
   (all four servers are IIS, which ignores case; Open States spells a space as a space, the
   listing as `%20`). The bill and the version label come from the version row the adapter
   built, so a listing never decides a bill's identity (rule 6: Washington's `-S2`, `.PL`,
   `.SL` suffixes stay version labels of one bill). A listed file with no version row is left
   alone: making version rows is the adapters' work.
2. **Raw first.** Each listing and each file is stored in object storage and `ingest.raw_objects`
   before it is parsed (rule 3): listings under source `bulk-text`, files under `bill-text`, the
   text fleet's source, so either path sees the other's fetches.
3. **Fetch only what is new or changed.** A version with no text is fetched unless its file was
   fetched with a 200 since the listing dates it; a version with text is fetched again only when
   the listing dates the file after its last 200 fetch (plus 60 seconds, since a listing gives the
   minute). A changed file is published with `replace`, which writes nothing when the text is the
   same (rule 4 holds anyway: text is not part of a bill snapshot). An error answer does not count
   as a fetch, so a Hawaii version whose `www` URL drew a bot challenge is fetched from `data`.
4. **One fetch per version.** The run claims each version's pending `fetch_text` job before it
   fetches, leaves a version whose job another worker holds, and after the text is written marks
   the version's pending, claimed, or dead `fetch_text` jobs done. A failure goes back through
   `fail_many` as the job's own failure would.
5. **The fleet's writer.** Texts are read with `fetch.read_text` and written in batches of 25 with
   `fetch.publish_texts`, so the line maps, sections, diffs and follow-up jobs are the fleet's.
6. **Politeness.** Every request goes through `PoliteClient` (robots.txt by RFC 9309, decision
   0314; the rule 13 User-Agent) or `FtpClient`, paced at 1 request a second per host through
   `ingest.host_pacing`, which the fleet's bookings use too, so the two never exceed the host's
   pace together. A listing robots.txt disallows skips the state for that run and is logged.
7. **Backfill.** The first run of each state is recorded as a `backfill` run; no run writes an
   event (rule 5).

`--report` lists the folders and prints, per state, how many current versions and how many
versions without text the listings cover, and fetches no file.

## Consequences

- The listing request is cheap (one per folder), but each file is still one request at the host's
  pace, the same as the fleet's. What the listings add is change detection (a corrected PDF is
  fetched again within the hour), a state's whole missing set handled newest first in one run,
  dead links found without a fetch (a version whose file no listing shows is counted, not
  fetched), and Hawaii versions on the challenged host fetched from the open one.
- The shared helper (`parse_iis`, `parse_dos`, `key`, `sync`) takes any `State`; another IIS or
  FTP listing state is one more entry in `STATES` with a recorded fixture.
- `FtpSession.dir_lines` (LIST) joins `list` (NLST), for a listing with dates and sizes.
