# 1005: The workspace frame waits for its short reads only, and a page opened directly always fades in

- **Date:** 2026-12-29
- **Task:** K-1238
- **Changes:** decision 1003 (point 3: no more 250 ms wait), decision 0824 (the frame's one connection now answers in two parts), and design spec section 4.

## Context

After decisions 1003 and 1004 the owner found the first load of a workspace quicker but still abrupt, and asked for less. Two things were left.

- The layout waited for all of its reads before the page could begin its own. On production the ones about what is new and what was viewed take 30 to 60 ms each on average and up to several seconds after a quiet spell; every other one averages under 6 ms.
- A page ready within 250 ms of its layout was sent whole, so the window went from blank to complete in one frame, with no motion.

## Decision

1. **The layout reads in two parts, in one transaction** (`openWorkspace`). The access check, the menu, the folders with their counts, and the header come first, and the frame is drawn from them. What is new, how many bills the reader viewed, and the footer's last bill follow. All are sent in one batch, so this costs no round trip.
2. **A late value is passed as a promise, not wrapped in a loading boundary** (`lib/useLate.ts`). A count fades in where it belongs and a dot opens beside the name; no row moves. The footer holds its line for the last bill. On a refresh the value on screen stays until the next one is read. Under reduced motion both simply appear.
3. **A late read that fails is logged and left out.** The frame and the page stay. Before, it failed the whole workspace.
4. **A page opened directly sends its skeleton at once**, and always cross-fades in. The wait to see whether it was quick is gone, and a page that is ready before its skeleton was painted fades in too (`lib/reveal.ts`). It now covers every workspace page that calls neither `notFound()` nor `redirect()` itself. A click or a view switch inside the workspace still waits for the whole page (decision 0810).

## Consequence

- An outsider still gets a 404 and a signed-out reader still goes to sign in, because both are settled before anything is sent.
- Pages that may answer 404 (a bill, a list, a client, a draft, a vote, a chamber, a report, Followed legislators, topics) still arrive whole, after a frame that is itself quicker to read.
- A quick page shows its skeleton for about a third of a second. It has the page's shape, so nothing jumps.
- With scripts off, the page shows in place of its outline once it has all arrived (`workspace.css`, `@media (scripting: none)`), and its links and forms work as before. The dots, the viewed count, and the footer do not show on such a load.
