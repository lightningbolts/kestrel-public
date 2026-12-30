# 0901 Every toast and every "Copied" label moves like the rest of the site

- Date: 2026-12-23
- Task: K-1030. Builds on decisions 0493 (one ToastHost, `showToast`), 0822 (the actionable toast's
  clock and editorial motion) and design spec section 10 (Motion, Stable layout).

## Context

The owner, 2026-12-23: "All toasts should also have seamless animations (i.e. copy citation is very
abrupt) like the rest of the site as well." `components/Toast.tsx` mounted `.toast` with no motion
and returned null when its time was up; `ToastHost` keyed each toast by number, so a second toast
replaced the first at once. Several client components (PickButton, the alert forms, the shortlist,
PositionSelect) drew their own keyed toast, so they blinked the same way. Buttons that swap Copy for
Copied changed width and swapped the word in one frame.

## Decision

1. **In and out.** `.toast` rises 8 px and fades in over 180 ms on `--ease`, as a CSS animation, so
   a toast the server rendered (a page's `?done=`) rises when the page paints, before scripts run.
   It leaves in 140 ms (fade and drop 8 px) and unmounts when that transition ends, or 80 ms after
   by a timer if `transitionend` never comes. The reading time (2.2 seconds, or 4.5 with an action)
   starts once the toast is fully shown and does not include the exit. `onDone` fires once, after
   the exit.
2. **One surface.** `ToastHost` keeps one `ToastSurface`, not keyed. A new message while one is
   fully shown cross-fades the words in place (the old line fades over the new one) and eases the
   toast's width and height from the old size to the new one; a message during an exit turns the
   exit round from its current opacity and position. The words fade on their own only over a box
   that is fully shown: a message that arrives while the box is still rising or turning round
   changes the words at once, so they arrive with the box and never dim as it turns solid (the
   review's flicker: a second Copy citation during the rise used to dip the words to 35% under a
   box still fading in). The same words again on a box fully shown nudge the whole toast 4 px down
   and back in 180 ms, words and box together. After hydration every `<Toast>` hands its words to
   the host (`showToast`), so the components that drew their own toast share the surface without
   changing; PositionSelect now calls `showToast`.
   The height is the one size the owner's list (opacity, translate, width) did not name. It eases
   only when a replacement changes it, mostly Undo's 44 px row giving way to "Restored"; without
   it the box shrank in one frame and clipped the old words as they faded.
3. **Speaking.** The host keeps one visually hidden `role="status"` region, mounted empty with the
   root layout and never removed, and puts each toast's words in it as a new line, so the first
   toast, a toast after a quiet spell and the same words twice are all announced. The animated
   surface is not a live region. `announce(text)` says words through the same region without a
   toast, for a button whose fixed `aria-label` hides its own Copied (the assistant setup's copy
   buttons).
4. **Page toasts.** A page toast takes `done` and `toast` out of the address with
   `history.replaceState` and marks its own history entry with its words. After a Back or Forward,
   and until the reader next presses a key or a pointer, a Toast with those words in that entry is
   the router's cached page replaying it and stays quiet, however long the restore takes; an
   in-place confirmation always follows a key or a pointer, so it is never held back. The
   server-rendered toast is its own surface and its own status region; once hydrated it claims the
   host until it has gone, so a toast shown meanwhile replaces its words on the same box instead of
   stacking a second one. With scripts off it shows at once with no motion
   (`@media (scripting: none)`) and stays.
5. **Centring.** The toast is centred by `left: 0; right: 0; margin-inline: auto; width:
   fit-content`, not `translateX(-50%)`, so the `translate` property carries only the motion and
   the phone rule (16 px from each side) has no transform to undo.
6. **Holding it.** Hover, focus and a pending action pause the clock as before (decision 0822), and
   hover and focus hold only a toast with an action, so a plain "Restored" that replaces Undo under
   the pointer still leaves on time. On its way out a plain toast takes no pointer events and an
   actionable one takes no clicks; hovering or focusing an actionable toast during its exit brings
   it back with its full 4.5 seconds. An action that shows its own toast (Undo says "Restored")
   does not end that new toast when it settles.
7. **Layer.** `z-index: 95`: above the side panel (40), the bell's phone dialog and the crop dialog
   (60), and a non-modal panel such as the assistant's. `--toast-bottom` (default 24 px) moves it up
   over a bar at the foot of the screen; K-1027 sets it for the assistant's phone bar. Native modal
   `<dialog>`s (search, keyboard shortcuts) are in the browser's top layer, above any z-index; none
   of them shows a toast today.
8. **Labels in buttons.** `components/SwapLabel.tsx` stacks every word in one grid cell, so the slot
   is as wide as the longest word and the button never changes size; the shown word fades in as
   the other fades out (160 ms). `useBrief(rest, ms)` returns the label to rest and restarts its time
   on a repeat. Used by the account's assistant setup, the draft editor and the home page's MCP
   address.
9. **Motion rules.** Only the toast's opacity, `translate`, width and height animate, and the
   words' opacity. Under `prefers-reduced-motion: reduce` the site-wide rule stops all of it, and the toast
   waits for no transition. This is an addition to the design spec's motion list (section 10):
   the toast's rise is the one motion that runs on page load outside the two demo pages.

## Consequence

- A new toast goes through `showToast` or `<Toast>`; never draw a `.toast` element by hand.
- A new timed label in a button uses `SwapLabel` with `useBrief`.
- `test/k921-toast.test.tsx` pins the clock and the replacement rules; `test/k1030-toast-browser.test.ts`
  samples every frame of the motion in headless Chrome with the real component.
