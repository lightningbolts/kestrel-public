# 0941 The top bar holds still, and a page never looks signed out for a signed-in reader

- Date: 2026-12-25
- Task: K-1083. Replaces where decision 0931 puts the wordmark; adds to decision 0788.

## Context

Three faults the owner saw on the live site.

1. **The public site sometimes looked signed out.** An access token lasts about an hour. Chrome fetches
   a page before it is opened (while its address is typed), and a link fetches its page as the pointer
   reaches it. Such a request must not renew the session (decision 0788), so with a lapsed token the page
   was drawn signed out, and the reader was then shown that copy.
2. **"Your workspaces" could take over 7 seconds.** It asked Click's sign-in server for the verified
   email, which only the offer to join a colleague's workspace needs, and drew nothing until the answer
   came. One hung connection could use the whole 10-second budget, because the retries only followed a
   connection that failed. Measured live on 2026-12-25: 15.3 s once, and 2.3 s and 7.0 s when the account
   page took 0.9 s and 3.0 s at the same moment. Usually it takes about half a second.
3. **The top bar moved between the public site and a workspace.** At 1,384 px the wordmark moved 156 px,
   and Search and the bell a few pixels, because the two bars had different gaps, orders, and heights.

## Decision

- **An early fetch with a lapsed session is refused** (401, never stored). The browser drops it, and the
  request made when the page is opened renews the session. Early fetches with a live token, and for
  readers with no session, work as before.
- **A page drawn signed out while the browser still holds a session asks once more** before it shows
  anything, at most once a minute. A session that is really over has no cookie left, so it never loops.
- **"Your workspaces" waits at most one second for the sign-in server.** Past that it is drawn without
  the offer to join by email domain, which returns with the next visit. It also reads the unread count
  once instead of twice.
- **One try at the sign-in server ends after 2.5 seconds** and is made again, within 6 seconds in all.
  A request that renews a session is still sent once and never cut short (decision 0811).
- **The wordmark, Search, the bell, Ask Kestrel, and the avatar have one place in every top bar**, at
  every width. The Menu button (public) and the Workspace button (workspace) stand left of Search.
- **A workspace page still starts on one of the bar's left edges.** From about 1,700 px that is the
  wordmark, as in decision 0931. On a narrower window the sidebar reaches past the wordmark, so the page
  starts under the bar's first link, wherever that link stands. The sidebar's rule stays one gutter to its left.

## Consequence

`test/k1083-steady-header.test.tsx` draws the public bar, the workspace bar, and the bar without a sidebar
in Chrome at 24 widths from 320 to 1,920 px and fails if a shared part moves by more than half a pixel.
The first click on a link fetched early with a lapsed token loads the page in full.
