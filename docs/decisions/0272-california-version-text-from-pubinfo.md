# 0272 California version text from the pubinfo zips

## Context

California had 50,558 live rows in `core.bill_versions` on 2026-11-27, and none had text. All of
them came from Open States:

- 39,938 are `billPdf.xhtml` links on leginfo.legislature.ca.gov. That host answers every
  automated request with a Cloudflare challenge, so their `fetch_text` jobs fail with HTTP 403
  (39,765 were pending, waiting to retry).
- 10,620 are `billNavClient.xhtml` bill pages, not the text of a version. Their jobs are dead.
- 261 jobs on `billPdf.xhtml` are dead as well.

The Legislature's own pubinfo zips on downloads.leginfo.legislature.ca.gov (decision 0160) hold
every version's text as XML: `BILL_VERSION_TBL.bill_xml` names a `.lob` file in the same zip.
Decision 0160 left reading it as a follow-up. The fast adapter is not deployed yet (its cron line
is commented out), and the source is already approved.

## Decision

1. **Text from the XML.** `adapters/ca_leginfo/text.py` reads each version's `.lob` (CAML) into
   plain text: the title, the Legislative Counsel's digest, the vote key ("Vote: majority",
   "Appropriation: no" and so on, tab-separated on one line), then the bill or resolution body,
   one paragraph per line. A section number begins the line of its first paragraph ("SEC. 2.
   Section 65583 of the Government Code is amended to read:"), so the existing section splitter
   finds the bill's sections. Struck text in an amended version is an `xm-deletion_mark`
   processing instruction, which the parser drops, so the text reads as the version now stands.
   A `.lob` with no bill or resolution body (GRP 1, which is not a bill) is counted as
   `text_unreadable` and skipped.
2. **Through the text job's own storage.** The steps after the fetch in `fetch_text` are now
   `text.fetch.publish_text`, and both callers use it: the text object under its SHA-256
   (`text/<h[:2]>/<h>.txt`), `text_sha256`, `text_object_key`, sections, line maps (none, since
   there are no pages), neighbour diffs, and the summary, detail and related-bill jobs.
   `pdf_object_key` holds the raw key of the zip the text came from, which is the stored payload
   behind the text (rule 3). A changed text replaces the old one and first clears what was
   made from it: diffs, summaries, summary lengths, the detailed summary, and the bill's
   related-bills signature when it came from this version (their jobs reuse a cached result
   while the version id is the same).
   A version an amendment draft uses keeps its sections and line map, and the rest are split
   again (decision 0280).
3. **When.** The daily runner reads the text of every version row in each zip it applies, after
   the zip is stored raw and while it is still in memory. The pubinfo mirror keeps each version's
   XML hash, text hash and source key, so an XML that has not changed is not read again. After a
   bill commits, each of its versions whose stored text differs is published. Versions are
   matched to `core.bill_versions` by URL (both the https and the old http form), so an Open
   States row at the same `billPdf.xhtml` URL gets the text too. The weekly full check also
   re-queues bills whose text changed. A bill whose text fails to publish (an object storage
   error, say) goes on the cursor's `text_retry` list, which each run publishes first. The
   mirror already holds that text's hash, so nothing else would notice it again. The list is
   kept apart from `pending`, so a text that keeps failing never holds a backfill open.
4. **Rules 4 and 5.** Text is not part of the bill snapshot. It never changes `content_hash` or
   `changed_at` and records no event, in a backfill or a live run.
5. **No text jobs on leginfo.** The normalizer no longer queues `fetch_text` for a URL the job
   can never read: a bill page, or a host in `text.hosts.UNREACHABLE_HOSTS`
   (leginfo.legislature.ca.gov). This covers Open States versions and the fast adapter's alike.
6. **Old jobs are left as they are.** The dead CA jobs stay dead. The pending CA jobs that
   failed with HTTP 403 die on their next attempt through the existing unreachable-host check,
   with no request to the host. No job row is deleted or edited.
7. **Backfill of the text already missing.** The command line
   `python -m kestrel_ingest.adapters.ca_leginfo.text <zip url>` takes one zip on
   downloads.leginfo.legislature.ca.gov, stores it raw, and publishes the text of every version
   core holds at a matching URL that has no text yet. A version that already has text keeps it
   (`text_kept`), because an archive can be older than a correction the daily runner wrote.
   It writes nothing to the mirror and no events. Run it on the
   worker server, not from CI or a web request:
   - `https://downloads.leginfo.legislature.ca.gov/pubinfo_2023.zip` for 2023-24 (1.26 GB);
   - `https://downloads.leginfo.legislature.ca.gov/pubinfo_2025.zip`, or the newest
     `pubinfo_daily_<Day>.zip`, for 2025-26. Deploying the ca-leginfo cron does the same for
     the sessions in the full dump, on its first load or first full check.

## Consequence

- California versions get text from an official free source with no key, and no request goes to
  the Cloudflare-protected host.
- One full dump holds about 42,660 XML files (1.8 GB uncompressed). Reading them takes about 3 to
  4 GB of memory with the zip itself. A backfill of both sessions writes about 40,000 texts and
  queues a summary, a detail summary and a related-bills job for each, as the text job does.
  That language model cost should be weighed before the backfill runs.
- The 10,620 `billNavClient.xhtml` rows from Open States stay without text. They are bill pages,
  and the matching `billPdf.xhtml` version rows carry the text.
- Known limit: the section splitter treats an uncodified section number inside an amended law
  section, such as the Budget Act's "SEC. 5.25.", as a heading of its own. The text is right;
  only the section list is finer than the bill's own sections.
- A version an amendment draft uses keeps the sections and line map of the text the draft was
  written against (decision 0280).
- The first full backfill on the archbox (2026-11-28) went one text at a time: a HEAD and a
  PUT per text, each on a new HTTPS connection, about 2 texts a second, then about 15 database
  round trips per version at about 60 ms each. That would have taken more than a day for the
  two sessions. The command now sends 16 texts to object storage at once (`--uploads`) and
  writes versions on 4 more connections (`--writers`), each writer taking whole bills so a
  bill's versions are written in order by one connection. Four writers, the archbox jobs' four
  `kc-slot` connections and the text fleet's three stay inside the normalizer's 15 pooled
  connections. The daily runner still writes on its one connection.
- Not yet proved on the worker: the memory and object-storage time of a full backfill.
