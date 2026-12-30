# 0683 The AI models account page

## Context

Decision 0681 (K-700) built bring-your-own-model AI answers: storage, presets, provider adapters, routes, and browser helpers. K-702 builds `/account/ai`, where a reader sets up their own model. The spec has no account section in the design spec and says nothing about where a reader's key, on-device choice, or default preset live.

**Owner decisions (2026-12-08), as recorded in decision 0681.** Readers bring their own model, so Kestrel pays $0 for this feature: (a) their own key for Anthropic, OpenAI, Google Gemini, or OpenRouter, held only in their browser's localStorage, sent per request in a header to Kestrel's own Worker route, which calls the provider and streams back; the key is never stored or logged; answers made this way go to a shared public cache; (b) Chrome's built-in on-device model (no key), whose answers stay in a private per-user cache. The existing worker summaries (decisions 0010, 0065, 0072, 0251) keep running unchanged. A labelled LLM Vote outlook is approved now. Any signed-in user may generate (rule 18); anyone may read saved answers.

## Decision

- **Route.** `/account/ai` is a members' page like `/account`: it is in `PRIVATE_ROUTES`, so the middleware sends a signed-out page request to sign-in (and answers 401 to JSON), and the page calls `requireUserId("/account/ai")` too. It uses the account page's width (`PAGE_WIDTHS["/account/ai"]`, reading) and its frame and styles. `/account` links to it with one button in its head, labelled "AI models".
- **Browser storage contract** (shared with K-701, which reads it with its own read-only helper). `lib/ai/client/defaults.ts` is the only writer.
  - `kestrel.ai.defaults`: JSON `{"task","audience","length","format","language"}` with the ids of `lib/ai/presets.ts`. A missing or unknown value falls back, value by value, to summary / public / words_100 / paragraph / en.
  - `kestrel.ai.onDevice`: `"1"` when the reader turned Chrome's built-in model on; absent otherwise.
  - The key stays where K-700 put it (`kestrel.ai.key.v1`, `lib/ai/client/keys.ts`).
- **Model provider.** Provider (the site's menu select), API key, and Model (a text field with the provider's K-700 models as suggestions, OpenRouter's `:free` models first; every Gemini model has a free tier on AI Studio, so K-700's order stands). No `<form>` wraps these controls and the key field has no `name` and `autocomplete="off"`, so nothing can post the key and the browser has nothing to submit. Save key and Remove key touch only localStorage and send no request. Test key sends the key only in `X-AI-Key` to `POST /api/ai/test-key`. After a save the field is emptied and the key shows only as its last four characters, in the field's placeholder (`•••• abcd`). A key test answers on one status line that keeps its height whether empty or full.
- **On-device model.** The switch follows `onDeviceAvailability()`. With no model (unsupported or unavailable) it is off and disabled, and the line says so. When Chrome must download the model, turning the switch on calls `LanguageModel.create()` from that click (Chrome starts a download only in a user gesture), closes the session at once, and shows the download's progress on the same fixed-height line.
- **Default preset.** The panel's five pickers with its labels and options, each saved at once on change; no Save button.
- **Your usage.** Drawn on the server through `asUser` and K-700's `usagePage` (the same read as `GET /api/ai/usage`), so it reads with scripts off: date and time in the reader's local time (`LocalTime`), task, provider, model, status in words, total time, and tokens in and out. The one `Pager` pages by keyset: "Older" carries the cursor in `?after=`, "First page" returns, and both keep their places, so quick clicks never move the page (decision 0526). A cursor that names no row shows an empty page with the way back to the first.
- **Without scripts.** The page, its prose, and the usage table render. The key, on-device, and preset controls need scripts, so they render disabled until the page hydrates (the key controls) or stay off (the switch). The site has no noscript message pattern, so none is added.
- **Words.** The prose is Neon's, as written. Table heads, status words (Done, Failed, Limited, Rejected), and provider names are bare labels; a key test's row reads "Test key" and an on-device row's provider reads "On-device model".
- **Tests** render each section's view for each state (`renderToStaticMarkup`) and run the save, test, and remove steps against a stubbed localStorage and fetch. The repo has no DOM test environment, and adding one is a dependency over 1 MB.
- **Styles** for the page's few new rules live beside it in `app/account/ai/ai.css`.

## Consequence

- A reader's key, on-device choice, and default preset are per browser: a second device starts empty. Clearing site data clears all three.
- K-701's panel reads the two keys above and must not write them.
- The design spec has no account section, so no line was added there.
