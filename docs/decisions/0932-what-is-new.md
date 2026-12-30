# 0932 One page for everything new

- Date: 2026-12-25
- Task: K-1068. Builds on decisions 0040 (new since you last looked), 0132 (the alert bell), 0696
  (alert history) and 0917 (the caught-up line).

## Context

"48 new actions since you last looked" named a number and nothing else. To learn what the 48 were, the
reader had to open each highlighted bill. The owner asked for one page with every exact action, and the
same for alerts.

## Decision

1. `/w/<workspace>/new` lists every action behind the count, newest first, in the Activity view's own
   columns: the bill, exactly what happened, the title, the position and the client. `?list=` and
   `?client=` narrow it to one folder. "See what is new" beside the count on each folder leads there.
2. Its other view lists the alerts unread in the bell, in the alert history's own table.
3. The count, the highlight and the page read one rule, `lib/data/seenFloors.ts`, so they cannot
   disagree. Opening the page marks nothing as seen; "Mark all as seen" does, as before.
4. Followed legislators keeps its own feed, which is already that list.

## Consequence

`test/k1068-new-activity.test.tsx` holds the page to the count, to one folder, across pages, and to the
reader's own workspace and client.
