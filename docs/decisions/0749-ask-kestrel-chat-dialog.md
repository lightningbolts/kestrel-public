# 0749 Ask Kestrel is a compact chat dialog with a saved-chats sidebar

- Date: 2026-12-11
- Task: K-795
- Builds on: decisions 0526, 0682, 0727, 0728, 0733, and 0735

## Context

K-737 shipped Ask Kestrel as a 480 px side drawer that slid in from the right edge; K-743 put the
saved chats behind a "Chats" text button that replaced the conversation in the same panel. The owner
(2026-12-11) rejected that shape: "Something more compact, like a dialog that appears growing from
the Ask Kestrel button, but with the sidebar and standard chatbot UI that so many frontier providers
already have." The reference is the Claude desktop app: a narrow left sidebar with New at the top and
the saved chats below, the conversation on the right, and the composer pinned at the bottom. The
owner's screenshots also showed a squeezed input beside a suggestion chip and a four-step list that
read "Step 1 of 4 / Read a bill / Step 2 of 4 ...".

## Decision

- **One dialog, two geometries.** The same native `<dialog class="ask-drawer">` stays, with its
  `showModal()`, focus trap, Escape and backdrop close, scroll lock, focus return, 400 ms unmount
  fallback, `data-closing`, first-open `DrawerShell`, and lazy chunk. Above 480 px it is fixed at
  `min(720px, 100vw - anchor right - 16px)` by `min(560px, 100dvh - anchor - 16px)`, with its top 8 px below the Ask
  button and its right edge on the button's right edge, at least 16 px from either viewport side.
  The button's `getBoundingClientRect()` is written to `--ask-anchor-top` and
  `--ask-anchor-right` on the dialog, and again on every resize while it is open. The dialog grows
  from the button's corner with `ask-drawer-in` (`scale(0.92)` and opacity 0 to none) and shrinks
  back with the reverse `ask-drawer-out`. The scrim is the existing `--scrim` token (lighter than the
  old 0.4 black). At 480 px and below the full-height `100dvh` sheet and its `ask-sheet-in/out` and
  downward drag are unchanged.
- **Radius.** The site has no radius token; the dialog uses the 14 px radius its menus, cards, and
  other dialogs already use, with `1px solid var(--line)` and `var(--shadow-dialog)`.
- **Two columns.** A CSS grid holds a 200 px sidebar and the conversation. The saved chats come from
  K-743's `ChatsList` unchanged, including More, Rename, Delete, and Delete all; the open chat is
  `aria-current="true"`. The header holds the sidebar toggle (`aria-expanded`, `aria-controls`), the
  title, and an icon close. The sidebar opens by default above 768 px, is collapsed from 481 to
  768 px, and is an overlay on a phone, closed by choosing a chat or by the toggle. A collapse
  animates only the sidebar's transform and opacity; the grid changes its column at the end of the
  animation (with a timer fallback and an instant change under reduced motion), so nothing reflows
  mid-slide.
- **Composer.** The page suggestion is a starter in the empty conversation, near its bottom. The
  composer is one row: the input (an `<input>`, so the existing single-line contract and its tests
  stay), the K-769 model picker, and Send/Stop, all at `--control-h`; the input keeps at least 60%
  of the row.
- **Steps.** One collapsed `<details>` row per turn: "Worked through N steps" (singular "1 step"),
  or the working line with N steps and a spinner while it runs. Inside, one line per tool call with
  an inline icon for search, read, count/compute, or refused. The old "Step N of M" marker is still
  stored on saved turns but is never drawn. The running line keeps the existing Neon string
  `ASK_COPY.working` ("Working...") and appends the count, so the owner's words and the existing
  pinned copy agree.
- **Streaming.** The answer box exists from the turn's start with one reserved line. The running
  status and the done status (model, as-of, Sources) share one grid slot and cross-fade on opacity
  for 160 ms on `--ease`; nothing below moves.
- **Copy.** New prose lives in `lib/assistant/client/dialog-copy.ts`, marked `// COPY: Neon`.
  K-769's two picker placeholders stay in `picker-copy.ts` (from main) for the same reason: the K-737 review
  keeps inline copy markers out of `copy.ts`.

## Consequence

- Opening and closing never move the page; the dialog is fixed and the scroll lock is unchanged.
- The phone keeps the sheet and drag it had. The tablet width (481 to 768 px) opens with the sidebar
  collapsed and the conversation full width.
- The first load grows by 1 kB on `/account` and `/w` for the shell's new frame classes and the
  anchor helper; every other route is unchanged. QuickJS stays out of every first load.
- Four K-737/K-743 assertions described the old side drawer or the old "Chats" text button and the
  old step markers; they are updated in one separate commit.
