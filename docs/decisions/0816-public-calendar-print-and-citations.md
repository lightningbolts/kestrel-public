# 0816. Public calendar files, citations, social metadata, and print styles

## Context

Kestrel's public pages need three lightweight reader utilities that stay entirely public:

- calendars need a single-hearing `.ics` file and a plain link from `/hearings` that works with
  scripts disabled;
- lobbyists and lawyers copying a bill or vote need a citation that includes the jurisdiction,
  session, version label when one exists, status or tally, official source when available, and
  canonical URL;
- reporters and residents sharing links need factual OpenGraph and Twitter metadata on Bill, Vote,
  and Person pages, never workspace data;
- residents printing a bill or a roll call need a clean paper document.

The plan names `globals.css` for print rules, while this task keeps them in their own
`app/globals.css` (keeping `app/styles` unchanged for `k795-css.test.ts`).

## Decision

1. `apps/web/lib/ics.ts` is a dependency-free RFC 5545 generator. It uses the hearing id as the
   stable `UID` (`hearing-<id>@kestrel`), writes timed events with UTC `DTSTART`/`DTEND`
   (`...Z`) so no `VTIMEZONE` definition is required, defaults a missing end time to one hour
   after the start, omits a missing location, escapes `TEXT` values (`\\`, `\,`, `\;`, `\n`),
   folds content lines at 75 UTF-8 octets without splitting a character, emits
   `STATUS:CANCELLED` for a cancelled hearing, and derives `SEQUENCE` from the persisted
   revision. A hearing
   with an unknown time (the local-midnight sentinel from `lib/data/public.ts`) is emitted as a
   date-only `VALUE=DATE` event with the next day as its exclusive end and "Time not posted." in
   the description, never as a midnight appointment. `GET /api/hearings/[id]/ics` passes the
   hearing's persisted monotonic revision (`core.hearings.last_run_id`) as `SEQUENCE`, so a
   cancellation cannot regress below an earlier reschedule.
2. `GET /api/hearings/[id]/ics` returns `text/calendar; charset=utf-8` with
   `Content-Disposition: attachment; filename="hearing-<id>.ics"`. It is marked `route.public(...)`,
   listed in `PUBLIC_ROUTES`, covered by the middleware's per-IP public rate limit, reads only
   public core tables through `withPublic`, and answers 404 for an invalid UUID or an unknown
   hearing. The file's `URL` prefers the legislature's official testimony sign-up link when one is
   on file, then the agenda link, then the public hearing anchor.
3. `apps/web/components/CopyCitationButton.tsx` is separate from the assistant's icon copy
   control. It renders a plain `.btn.small` button, writes `text/plain` and `text/html` through
   `ClipboardItem`/`clipboard.write` where supported, falls back to `clipboard.writeText`, calls
   `showToast("Citation copied")` on success, and includes a server-rendered `<details>`
   disclosure carrying the formatted plain-text citation so the citation remains readable and
   selectable with JavaScript disabled.
4. `apps/web/lib/publicMetadata.ts` holds the Bill, Vote, and Person `openGraph` and `twitter`
   builders outside the App Router page modules, so the pages export only Next.js-supported
   values. Their descriptions carry bill number, stage, and only a sponsor stored as primary;
   vote result, Aye/Nay tally (only for a roll call, never a voice vote or a committee report), and
   party split; or legislator party, district, role, and place. Bill metadata uses the same
   resolution-aware `stageLabel` as the page and citation. No workspace name, position, client, or
   draft can enter these builders. Vote citations name a committee report's signatures or a voice
   vote instead of inventing numerical tallies.
5. `apps/web/app/globals.css` holds one top-level `@page` rule and one `@media print` block.
   It hides the sticky header, navigation, footer switches, and interactive buttons/controls while
   keeping the serif title, bill text and diffs, tallies, seat chart, and source lines on a white
   page, and resets the bill title's two-line clamp and hidden overflow so a long official title
   prints whole. It is imported after the area stylesheets and before `utilities.css`, so
   utilities stay last as the stylesheet split test requires.

## Consequence

Hearing downloads and print output need no new dependency and no user session. Changed or
cancelled hearings keep their original calendar UID and a monotonic sequence, so a subscribed
client replaces or cancels the same event instead of adding a duplicate or treating a newer
change as older. The print sheet is global, unlike the workspace-only print rule in
`workspace.css`, and public social cards cannot leak workspace data. The action adds one public
route to `PUBLIC_ROUTES` and one stylesheet to the layout import list.
