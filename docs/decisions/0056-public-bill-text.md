# 0056 Bill text and diffs on the public bill page

## Context

Design spec section 9 lists "bill text" among the public bill page's sections, but the page never printed it. K-12 built the text fetch, the section rows (`core.bill_version_sections`), the stored diffs (`core.bill_version_diffs`), and the diff view, and only the workspace bill page used them. The owner asked on 2026-11-22 for the full text and the diffs on the public page.

Two limits shape it. A version can be very long: in production the 99th percentile is about 320,000 characters and the longest is 3 million, too much for one page and one shared cache entry. And the public page reads from the shared cache in a read-only connection, so it should not queue work for the worker the way the workspace page queues a diff for any pair a reader picks (decision 0050).

## Decision

1. **Bill text.** After History, a "Bill text" section prints one version's sections in one box, in the bill-text serif (18 px at 1.7). It shows the newest version with text unless `?version=<id>` names another of the bill's versions with text. A switch above the box lists the versions with text, and a note names the version, its date, its page count, and links to the official text.
2. **Length limit.** The page prints at most 200,000 characters of a version (`TEXT_LIMIT`), cut at a paragraph break, then says how much it showed and links to the official text for the rest.
3. **What changed.** When a bill has more than one version, a "What changed" section shows the stored diff with the same view the workspace uses. The public page offers only the version-to-version steps, which the worker stores when the text arrives, and no free pair. A pair in the address with no stored diff says it is not compared yet. Nothing is queued.
4. **Caching.** The versions and summaries, each version's text, and each pair's diff are separate shared cache entries under the bill's tag. The address picks a version and a pair only among the bill's own versions with text, so a made-up id makes no entry.
5. **Unsectioned versions.** The section split kept only a title and numbered sections, so a joint resolution or memorial with no "Sec. 1." had no rows and nothing to print. The split now gives such a version one section headed "Text", ordinal 1, change kind "none", holding everything after the title. `text.backfill --sections` (the worker job `text-sections`) queues every version whose text is stored but has no section past the title; the job splits the stored text again and fetches nothing.
6. **Choices kept.** Picking a text version keeps the comparison in the address (`from`, `to`), and picking a comparison keeps the version.
7. **Source line.** `core.bill_versions` does not record when the text was fetched, so the text panel's source line says the read time is not recorded, as the workspace diff panel already does when no diff is stored.

## Consequence

- Every bill whose versions have text shows it publicly. States loaded from Open States show text once their versions are mapped into `core.bill_versions` (K-47, decision 0057).
- After deploy, run the `text-sections` worker job once so versions already stored get their "Text" section.
- Recording a fetch time per version would let the source line give a time. That needs a column and a migration, and is left for later.
