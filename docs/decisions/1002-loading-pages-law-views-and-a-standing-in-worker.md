# 1002: Large pages load without a React error, the icicle and web hold still, and a stood-in worker is not a failed deploy

- **Date:** 2026-12-29
- **Task:** K-1234. Adds to the patch of decisions 0481, 0830, and 0984, and to decisions 0642 and 1001.

## Context

1. **React error 418 on large pages.** `/law/va`, `/law/ca`, and `/rules/wa/WAC-8` sometimes logged a
   hydration error, and React then drew the page again. In a local production build of main it came up in
   up to 24 of 180 loads. When React takes over an element whose children have not all arrived, it stops
   and starts that element again, but it leaves its place in the page among the children. It then looks
   for the element there and does not find it. React fixed this after the copy that Next.js 15.5.31
   bundles (`19.2.0-canary-0bdb9206-20250818`); the `react-dom` 19.3.1 we install has the fix.
2. **The icicle's second row looked empty** under a title with thousands of sections. Each band was thinner
   than the line drawn around it. Parts past the first 700 read had no band at all.
3. **The web moved the page** by 0.04 to 0.08 when the drawing took the place of the outline.
4. **Every deploy failed while the worker server was down,** although the archbox was doing its jobs. A real
   failure would have looked the same.

## Decision

1. `patches/next@15.5.31.patch` also carries React's own change to `replaySuspendedUnitOfWork`, copied from
   `react-dom` 19.3.1, in both browser builds.
2. In the icicle's second row, neighbors under one part join until their block is 7 of the drawing's 1,000
   units wide. A joined block takes the shade of its most changed member and opens the part above. A part whose own
   parts were not all read is one block with its section count.
3. The server sends the web's frame: its controls, an empty canvas, and its notes. The outline is in
   `<noscript>`, and a browser with scripts off hides the frame.
4. The deploy's worker job warns and passes when SSH cannot connect **and** the archbox's `kestrel-standin`
   service is active. That service runs only while the worker server is down and stops itself when the
   server answers. If the server cannot be reached and nothing stands in, or the deploy fails on the server, the job
   fails as before.

## Consequence

- `test/k928-next-patch.test.ts` fails if a Next.js bump loses the React change. Drop it when Next.js
  bundles React 19.3 or later.
- A red deploy means something is wrong again.
