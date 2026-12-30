# 0727 The Ask Kestrel capsule and its lazy drawer

Date: 2026-12-10

Task: K-737. Builds on decisions 0526, 0681, 0683, 0702, 0713, and 0718.

## Context

K-735 gives the browser `POST /api/assistant/turn`, a server-sent event stream of `step`, `tool`, `text`, `code`, `resume`, `done`, and `error` events. K-742 gives the `run_code` sandbox on the reader's machine. The plan asks for "Ask Kestrel" in the header at every width, a side drawer on desktop and tablet and a full-height sheet on a phone, loaded only on the first click, and no new server read when a page renders.

The header already holds the alert bell. Two separate round buttons would read as two controls; the design spec's controls are soft pills, and the segmented control is one track with parts inside it. The owner asked for one capsule that holds both, with the bell's behaviour and tests untouched.

A review of the first build found that outside links stayed clickable, the streaming draft bypassed the link filter, a stopped or failed turn left a dangling question in the conversation, a tool cap shut the composer for the rest of the page, and new header rules hid existing items. The owner also asked for the site's own motion on the new pieces (2026-12-10).

## Decision

### 1. One capsule, two buttons

`components/assistant/HeaderCapsule.tsx` draws one `.ask-capsule` pill: one border, one `999px` radius, and a 1 px divider between its cells. Each cell is its own button with its own 2 px navy focus ring and at least a 44 px hit area: the existing `AlertBell` button and the new `AskButton`. `AlertBell` is not edited; only its outer `div.bell` sits inside a cell. The bell cell's fixed width reserves the badge's room, so a count that appears or grows never changes the capsule's width.

The capsule is signed-in aware by one prop: `unread` draws the bell, and no `unread` draws Ask alone at the same height. The public layout always renders the capsule, passing `unread` only when the profile is signed in; `AccountBar` renders it in every workspace and account page. The capsule's own CSS changes nothing in the public header beyond collapsing the Ask label to its icon at 640 px and below; Search, the Workspace link, and every other header item keep their main-sheet rule.

### 2. A lazy drawer with a first-open shell

`HeaderCapsule` holds no static import of the drawer. Its first click shows `DrawerShell` at once, in the drawer's own frame with its title and `.sk` skeleton lines, and calls `import("./Drawer")`. The shell is a first-load component that imports no drawer and no sandbox. When the chunk arrives the real drawer replaces it; if the chunk fails, the shell closes. The turn client and the drawer's own `run_code` handler reach `lib/assistant/sandbox/client` only through `import()`.

### 3. Side drawer, phone sheet, no page movement

`Drawer.tsx` is a native modal `<dialog>` through `useModal`: Esc and the backdrop close it, the browser keeps the page behind inert, and `trapFocus` wraps Tab and Shift-Tab. The page's scroll is locked with `html.style.overflow = "hidden"` and restored with the exact `scrollX`/`scrollY` recorded on open. The dialog is fixed and overlays the page, so the page and footer never move. It is `100dvh` tall in both forms: a 480 px side drawer on wider screens and a full-width sheet at 480 px and below, with the composer as a non-growing footer so the on-screen keyboard shrinks the sheet above the input.

### 4. The turn on screen

`lib/assistant/client/turn.ts` posts the conversation, the page address, and the key in `X-AI-Key`, reads the same SSE events, and continues a `run_code` pause inside the same call: it runs the sandbox client, then posts the same route with `resume` and `code_result`. Stop aborts the request. The conversation is memory only until K-743 saves threads.

A turn that stops or fails takes its question back out of the in-memory conversation (`lib/assistant/client/conversation.ts`), so the next question sends one user message and Retry adds the question once. A tool cap and a provider error belong to their turn: the drawer draws the line and Try again beside that question and leaves the composer ready for the next one. Only not signed in, no model, and the daily limit keep the composer shut.

`DrawerView.tsx` draws one line per `step` and `tool` event, the answer as safe Markdown, a Sources list, the checks line, and the model and as-of time. A link is clickable only when it is a Kestrel page (a path that does not begin `//`, or the site's own origin) and the checks did not flag it. Every outside address, `javascript:` link, protocol-relative link, and flagged page becomes its label or plain text; the streaming draft goes through the same filter with no checks, so an outside link is never clickable mid-stream. The tool fallback and every tool line live in `copy.ts` under `// COPY: Neon`. The as-of time is the moment the answer arrived, because the protocol carries no newest-record timestamp; the drawer adds no read to find one.

### 5. States and the first suggestion

The drawer has one plain line and one action for each state: not signed in (Sign in), no model (AI key settings at `/account/ai`), and daily limit (Close). A tool cap and a provider error render inside their turn, the provider error with Try again. Rejected keys and provider limits use the provider-error line. The tool cap is recognised from the MCP cap's own refusal text in a `tool` event.

On a bill, person, committee, vote, dashboard, or map path, the drawer reads the `h1` and, for a bill, the `bill-no` already on the page, and offers "Ask about <subject>". Nothing is read from the server.

### 6. Motion

The new pieces use the site's existing motion, never new curves: `--ease` (`cubic-bezier(0.32, 0.72, 0, 1)`), the `drop` keyframes, the menu exit pattern, and the segmented-control glide.

- The side drawer slides from `translateX(100%)` to 0 in 260 ms and its `::backdrop` fades in with it. Close keeps the dialog mounted with `data-closing`, plays the reverse, and unmounts on `animationend`; `useModal` falls back to 400 ms (the menu copy's `MAX_MS`) and returns focus to the Ask button.
- At 480 px and below the sheet rises from `translateY(100%)`. Its head and handle drag it down with `transform` only; a release past 30% of its height or a quick flick closes it, and anything less springs back on `--ease`.
- Only `transform` and `opacity` animate. The step lines and the answer fade and rise 6 px in 160 ms. The answer area grows downward, and `.ask-drawer-scroll` follows the bottom only while the reader is within 24 px of it.
- Send and Stop share a fixed minimum width, so they swap without resizing the row. The capsule's hover and press use the `.btn` 120 ms feedback.
- `prefers-reduced-motion: reduce` has an explicit `animation: none` (and `transition: none`) rule for the drawer, sheet, scrim, steps, and answer.

## Consequence

- The header is one pill at every width, and the bell's behaviour, menu, and tests are unchanged. The capsule adds no header rule beyond its own Ask label.
- First-load JavaScript grows only by the two small button components and the tiny shell; the drawer and QuickJS stay lazy. The measured route sizes are in `docs/tasks/K-737.md`.
- Opening and closing the drawer never moves the page or the footer, and focus returns to the Ask button.
- The drawer cannot show an unverified or outside link as a link, streaming or finished. A number or link the checks flag is shown, not corrected.
- K-736 adds the on-device loop beside this keyed one; K-743 adds the saved chat list. Neither changes this capsule or drawer.

## Narrow header (375 px)

Measured with Playwright at 375 px, the signed-in public header (brand, Workspace, Search, Menu, bell and Ask capsule, avatar) ran 20 px wider than the screen, and the capsule at its tightest saves only 12 px. At 400 px and below, the Workspace text link is hidden; the avatar menu keeps its Workspaces item, so /w stays one tap away. No other header item changes. Signed out, the header already fits (360 px).
