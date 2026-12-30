# 0999 One glide to a state's panel

- Date: 2026-12-28
- Task: K-1231. Builds on K-951 (the topic page), K-1067 (InPlace), and design spec section 2.

## Context

A click on a state in the topic comparison opens a panel with an address ending in `#state`. The router
looked for that id before the panel had streamed in, so it went to the top of the page, and the panel
pulled the reader down again when it arrived. On production a click at 3,497 px went to 0, then to 1,947.

## Decision

- A link to a panel of its own page (`#state`, `#state-law`) never scrolls through the router.
  `lib/topics/reveal.ts` notes the click, and the page glides once, when the panel's skeleton is on the
  page. The panel that replaces the skeleton does not move the page.
- A shared link that opens with a panel goes to it at once, as does every click under reduced motion.
  Back and Forward are the browser's own.
- The law search fields keep their names for a screen reader only. The placeholder says what to type.

## Consequences

- A new panel opened by an address needs its id in `REVEAL_PARTS` and `RevealState` in its skeleton.
