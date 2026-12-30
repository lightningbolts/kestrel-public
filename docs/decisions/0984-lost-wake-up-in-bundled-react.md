# 0984: Carry React's lost wake-up fix in the Next.js patch

- **Date:** 2026-12-28
- **Task:** K-1217. Adds to the patch of decisions 0481 and 0830.

## Context

In CI run 52341647232 the invite form stayed on "Sending..." for 15 seconds after the server had answered
200, and "Waiting for a reply" still said "No open invitations."

Repeating the invite in a loop gives the same stuck page with the invitation saved. The fault is in the React that Next.js 15.5.31
bundles (`19.2.0-canary-0bdb9206-20250818`), which the app router uses in place of the `react-dom` in our
`package.json`:

1. An action that calls `revalidatePath` answers with the page drawn again. React draws it in a
   transition, and waits when a part of the answer has not been read yet.
2. When that part lands, React is told to try again. If it lands while React is in the middle of the
   same drawing, `pingSuspendedRoot` neither starts over nor writes the wake-up down.
3. The drawing ends, its lanes are marked suspended, and nothing schedules them again. The transition
   never finishes, so the button and the page keep their old state.

It is a race, so a busy machine only makes it more likely. It is not a fault of the test: any reader can
meet it, on any form or navigation that waits for data in a transition.

Measured on the archbox on 2026-12-28, two production builds side by side under the same load, one
invite per page load, 5 seconds to show it:

| Build | Invites | Hung |
| --- | --- | --- |
| Next.js 15.5.31 as patched before | 384 | 11 (2.9%) |
| With this change | 384 | 0 |

All 11 invitations were in the database. In the hung pages React's root had one transition lane both
pending and suspended, no wake-up recorded, and nothing scheduled.

What it was not: Playwright's trace marks the answer `net::ERR_ABORTED`, but Chrome reports that for many
complete `no-store` answers read as a stream. The live updates socket cannot open under `next start` and
its retries do nothing to the form.

Options weighed:

- **Move to Next.js 16.4 or later,** whose React has the fix. It is a major upgrade and its own task. No
  15.5 release has the fix; 15.5.31 is the newest.
- **Refresh the page after the action, or drop `revalidatePath`.** It covers one form of many, and the
  refresh is a transition that can be lost in the same way.
- **Patch the bundled React with React's own fix.** Chosen.

## Decision

`patches/next@15.5.31.patch` also changes `pingSuspendedRoot` in the bundled
`react-dom-client.production.js` and `react-dom-client.development.js`. A wake-up that arrives during the
drawing is recorded, so the lanes are tried again. It is the change of react/react#36134, already in React
19.3 and in the `react-dom` 19.3.1 we install.

## Consequence

- `test/k1217-lost-wake-up.test.ts` lands data in the middle of a drawing in the bundled React, in
  Chrome. Without the patch the page keeps "No open invitations."
- `test/k928-next-patch.test.ts` fails if a Next.js bump loses the change.
- Drop this part of the patch when Next.js bundles React 19.3 or later.
