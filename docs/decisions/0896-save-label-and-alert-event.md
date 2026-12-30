# 0896 A clear Save label, and alerts that show what happened

- Date: 2026-12-23
- Task: K-997

## Context

Signed out on a public bill page, "Track this bill" and "Save" sat side by side, and only a screen
reader learned from hidden text that Save keeps the bill in this browser. A topic alert could open a
workspace bill page for a bill on no list, where `billNews` has no row and "Changed since your last
visit" shows nothing, so the reader was not told what the alert was about.

## Decision

1. **Save says so.** The visible label is `saveButton` ("Save in this browser") from the brief's copy
   file. The screen-reader text adds only the bill number, never a second "in this browser". Save stays
   the plain pill; Track remains the only filled button.
2. **Links carry the event.** Bell rows, alert history rows, email and Slack links to a workspace bill
   page add `?event=<id>`. A message that groups several events uses the newest event by detection time
   and then event id. Followed-rule and organization alerts keep their own link paths. The sign-in
   redirect keeps the query string, and the workspace bill loader's fallback return path keeps `event`.
3. **The alert box.** When the `event` parameter is a valid numeric id (digits, at most 18), the page's
   existing workspace transaction reads that event by primary key and this bill's id. Only when the bill
   is on no list the reader can see does the page render `alertHeading`, the event in the same words,
   source and times as `SinceLastVisit` (one shared row component), then `alertNote`. A missing, bad,
   unknown or other bill's id shows nothing and is not an error. No parameter adds no query. A tracked
   bill keeps the current box with no second box. `core.bill_events` is public record, so the box says
   nothing about who else was alerted, and a client guest's bill access is unchanged.
4. **At most one next step.** Either box shows one link only when true: `reviewPosition` to `#positions`
   when any workspace position is due for review (`p.reviewDue` and a newest version) and that section
   exists; else `nextHearing` to `#hearings`, with the hearing day, when a next open agenda item is
   scheduled and the hearings section exists. Otherwise it shows no link.

## Consequence

- `InboxItem` carries `eventId` for bill rows. `lib/data/seen.ts` gains `billEvent`, and
  `SinceLastVisit.tsx` shares its row markup with `AlertEvent`.
- The workspace bill page adds no database work without a valid `event` parameter and keeps its
  existing round-trip budget.
- The copy module `lib/alertEventCopy.ts` holds the brief's five strings word for word.
