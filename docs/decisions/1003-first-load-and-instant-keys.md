# 1003: A workspace page shows its frame first, and a key in search never waits for motion

- **Date:** 2026-12-29
- **Task:** K-1235
- **Changes:** decision 0810 (a workspace page opened directly may now stream its skeleton), decision 0927 (how the Followed legislators dot is read), and design spec section 4.

## Context

The owner found the first load of a workspace slow and abrupt: over five seconds of a blank window, then everything at once. Measured signed in on the live site, one load of Insights took 5.9 s to its first byte and 9.0 s in all. There were three causes.

- The dot beside Followed legislators asked for the exact number of new items on every workspace page, 2.1 s on average and 4.6 s at worst, and every page waited for it.
- The site's scripts and styles were served with `max-age=0`, so the browser asked about each of some 40 files again on every load.
- Nothing was sent until the page's last read was done.

The owner also asked that whatever the keyboard does in the search dialog be instant, while the mouse keeps its motion.

## Decision

1. **The dot asks only whether anything is new.** When the newest 1,000 events do not say, it reads the events since the reader's own floor once, keeps roll calls and events on a bill a followed person sponsors, and stops at the first that counts. The count on the folder's own page stays exact.
2. **Files named by their content are kept for a year.** `apps/web/public/_headers` marks `/_next/static/*` immutable. A new build has new names.
3. **A late page sends its frame first.** Home, Insights, Needs attention, and History, opened as a document, send the workspace's bar and folders with the page's skeleton when their reads take more than 250 ms, and the page fades in over it (`components/FirstLoad.tsx`). A page ready sooner goes out whole and with no loading boundary: React sends a large boundary after its fallback and holds the fallback 300 ms, which would show a skeleton for a page already here. A click or a view switch inside the workspace still waits for the whole page, as decision 0810 wants. A page that calls `notFound()` or `redirect()` itself must not use it, because its status would already be sent.
4. **In the search dialog a key is instant and the mouse moves.** Opening with / or Cmd-K, the shade under the arrow keys and new results, Escape, and what Enter opens (the side panel, Ask Kestrel, a Track or Follow menu) take no animation. The same acts by mouse or touch keep theirs. The dialog follows what the reader used last (`lib/inputMode.ts`). A row that scrolls under a resting mouse does not take the choice. The spinner still turns, because it reports waiting.

## Consequence

- With scripts off, a slow first load of these four pages keeps its skeleton. They need a signed-in session, and a quick one still arrives whole.
- A skeleton can show for a moment on a first load. It is the page's own shape, so nothing moves when the page arrives.
- Other menus and dialogs keep their motion for both the keyboard and the mouse; this rule is for search only.
