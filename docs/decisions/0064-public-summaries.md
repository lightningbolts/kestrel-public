# 0064 Plain-English summaries on the public bill pages

- Date: 2026-11-22
- Task: K-53

## Context

The text worker has written a plain summary and a "what changed" note for every version with text
since K-12 (decision 0010), in `core.summaries`. The workspace bill page and the public "What
changed" panel already show them, but the public bill page did not show the plain summary. The
owner chose to show the summaries Kestrel already has before any new model work, and spec section 9
holds new ML back until after the pilot, so this task reads only stored rows.

## Decision

1. **Bill page box.** A "Plain-English summary" box sits right under "What it does". It shows the
   plain summary of the newest version that has one (versions in ordinal order, as
   `billVersions` returns them), so a new version without a summary yet falls back to the one
   before it, and the box names the version it describes so the reader can tell. With no plain
   summary on any version the section is left out entirely: no placeholder, no mock text.
2. **Label and source.** The box starts with "Machine-written." and the version it describes, says
   which model wrote it and that it may miss details, and ends with the usual source line: the
   summary's `created_at` as the as-of time, and a new source name, `bill-summary`, "Kestrel's
   summary job, from the Legislature's printed bill PDFs". It is a source name only; no adapter
   or run writes under it.
3. **Text page.** The text page shows one version at a time (decision 0058), so the shown version's
   own plain summary appears in the same box above its text. Switching versions switches the
   summary. A version without one shows none. "What changed" keeps its existing note.
4. **Reads.** Both pages already read `loadBillVersions`, a cached `sharedRead` tagged with the
   bill that returns the versions and the newest summary of each kind for each version. The pages
   pick the summary from that result, so nothing new is queried on page open (AGENTS.md rule 25).
   No migration.
5. **Wording.** The "What it does" box said "No plain-language summary yet." when the bill had no
   description. With a summary box right under it that read as a contradiction, so it now says
   "No official description yet."

## Consequence

A summary shows on the public pages as soon as the worker writes it and the bill's cache entry
refreshes (an event purge or the stale-while-revalidate window of decision 0062). The detailed
summaries planned next can reuse `PlainSummaryBox` with another style.
