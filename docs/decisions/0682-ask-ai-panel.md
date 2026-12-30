# 0682 The Ask AI panel on the bill and text pages

## Context

Decision 0681 (K-700) built the storage, presets, provider adapters, routes, and browser helpers for answers written by the reader's own model. K-701 adds the panel readers use, on the public bill page, the workspace bill page, and the bill text page. The design spec does not cover where the panel goes, how it loads, which picker is a menu, or how a vote outlook is marked.

**Owner decisions (2026-12-08), recorded here as K-701 needs them.**

- Readers bring their own model, so Kestrel pays $0 for this feature: their own key for Anthropic, OpenAI, Google Gemini, or OpenRouter, kept only in their browser's localStorage and sent per request in a header to Kestrel's own Worker route, which calls the provider and streams back; the key is never stored or logged; those answers go to a shared public cache. Or Chrome's built-in model (no key), whose answers stay in a private per-user cache because Kestrel cannot check them.
- The worker summaries (decisions 0010, 0065, 0072, 0251, Kestrel's own Gemini key) keep running unchanged. The summary box above the panel is not touched.
- A labelled LLM "Vote outlook" is approved now, ahead of spec section 9's M2 model, written only from stored facts and labelled as not a prediction model with no accuracy record.
- Any signed-in user may generate (rule 18: a session and a per-user daily limit); anyone may read saved answers.

## Decision

**Placement.** On the public and workspace bill pages, an "Ask AI" section directly under the "Plain-English summary" section (or where it would be when no summary is stored). It is about the summary's version, else the newest version with text, else the newest version. On the text page, it sits under the shown version's summary inside "Bill text", with a level-3 heading, about the shown version. A version with no stored text shows only the line that says so, with no controls and no script. A bill with no versions has no section.

**What changed.** The task compares the pair the reader picked in the text page's What changed section; elsewhere, and on the text page when no pair is picked, the shown version and the version before it with text. A version read from a scan is never compared (decision 0103). With no pair, the task is not offered.

**Loading.** The server draws only the heading, the intro, and a fixed-height placeholder (`AskAiReserve`); it reads nothing for the panel (rule 25). The panel is a separate chunk loaded with `next/dynamic` (`ssr: false`) after the page renders. It calls `GET /api/ai/outputs` only when it comes within 400 px of the screen or the reader touches it, once per preset, kept in memory for the page's life. Only `lib/ai/client/*` and the presets reach the browser; no provider adapter does (a test walks the panel's imports). Whether the reader is signed in is read from the sign-in cookie in the browser (the edge cache's rule), so the cached signed-out page needs nothing from the server; the routes still check the session, and a 401 shows the signed-out prompt.

**Stable layout.** The placeholder has the panel's frame at fixed heights: five picker fields (72 px each, in a grid of 18 rem columns, one column at 640 px and below), two help lines (two lines each, three on a phone), and the status row (44 px, 64 px on a phone). The panel replaces it without moving anything. Only an answer adds height, below the status row; the 400 px margin means a saved answer is usually in place before the panel is on screen. A streaming answer grows downward from a box with a minimum height.

**Pickers.** Task, Audience, Length, and Format are menus (`MenuSelect`): at phone width their labels do not fit one row of a segmented control. Language (English, Spanish) is a segmented control. The help line under the pickers shows the chosen task's and audience's help (Neon wrote help for those two only). The choice is kept in the address as `?ai=<task>.<audience>.<length>.<format>.<language>`, as the summary box keeps its length in `?summary=`. A new visit opens on that, else on the reader's default (`kestrel.ai.defaults`, written by K-702, read here read-only), else summary / public / words_100 / paragraph / en.

**Answers.** The newest saved answer for the preset shows, with the other models' answers offered as small switches. "Run my model" shows only when the reader's model has no saved answer for the preset yet. Errors show inline in the status row. Answers render through the shared Markdown component; links in an answer are shown as plain words (a bare address as code text), because the browser cannot check a link against the bill text the model read. The source line reads "As of <generated, in the reader's time zone>, from <the bill text source the page already names>".

**Vote outlook.** A neutral badge ("Not a forecast": ink text on `--sunk` with a `--line-strong` rim, no party, position, or result color), the disclaimer, and the facts the answer was written from, read from the `<facts>` block of the stored prompt. A fact that names a roll call links to the bill's votes (`#votes` on the bill page, the votes tab in a workspace). The stored facts carry no roll call id, so the link goes to the list of roll calls, not one.

**On-device input.** `lib/ai/client/onDevice.ts` needs the bill text in the browser, and the bill page has none. A private route, `GET /api/ai/input`, returns what the prompt needs (the bill and version labels, the stored text cut to the on-device cap, the earlier version's for What changed, and the stored facts for Vote outlook) through K-700's own readers. It needs a session (in `PRIVATE_ROUTES`), calls no model, and returns only text the text page already shows.

## Consequence

- The bill page's first load carries no panel code, and its server render reads nothing new.
- A saved answer longer than the space left on screen can still push content below it when the panel was already in view at load; the 400 px margin makes that rare.
- Neon's copy covers task and audience help only; length, format, and language show no help line until Neon writes one.
