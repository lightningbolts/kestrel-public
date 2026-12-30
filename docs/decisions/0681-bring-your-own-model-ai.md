# 0681 Bring-your-own-model AI answers

## Context

The owner approved on-demand AI answers on 2026-12-08 (the plan "On-demand AI summaries that cost Kestrel nothing"): a reader picks a task, an audience, a length, a format, and a language, and gets an answer about one version of a bill. Kestrel must pay nothing for it. The worker's summaries (decisions 0010, 0065, 0072, 0251), written with Kestrel's own Gemini key (`SUMMARY_MODEL_API_KEY`), stay as they are.

The spec does not cover a model call paid by the reader, a shared cache of such answers, or a vote outlook before section 9's model. AGENTS.md rule 18 asks a language model route for a session and a per-user daily limit; rule 24 keeps heavy work off the web request; rule 15 asks for row-level security on every `app` table.

K-700 builds the shared parts (tables, presets, provider adapters, routes, browser helpers). The panel on the bill and text pages is K-692; the account page `/account/ai` is K-693.

## Decision

**Owner decisions (2026-12-08), recorded here.**

- Readers bring their own model, so Kestrel pays $0 for this feature, in one of two ways:
  - **Their own key** for Anthropic, OpenAI, Google Gemini, or OpenRouter. It is held only in the reader's browser (`localStorage`, one entry: `kestrel.ai.key.v1`), sent per request in the `X-AI-Key` header to Kestrel's own Worker route, which calls the provider and streams the answer back. The key is never stored or logged. Answers made this way go to a shared public cache.
  - **Chrome's built-in model** (the Prompt API, no key). Its answers stay in a private per-user cache, because Kestrel cannot check how they were made.
- The existing worker summaries keep running unchanged: nothing in `core.summaries`, the text worker, or the summary boxes on the bill and text pages changes.
- A labelled **Vote outlook** is approved now, ahead of spec section 9's M2 model. It is written only from stored facts and says it is not a prediction model and has no accuracy record.
- Any signed-in user may generate (rule 18: a session and a per-user daily limit). Anyone may read saved answers.

**Why the provider call goes through the Worker.** If the browser called the provider itself, nobody could vouch for an answer, so no answer could be shared. With the Worker in between, Kestrel sees the provider's own answer and can put it in the public cache, so the next reader of that preset pays nothing and waits for nothing. The Worker only forwards one request and waits on the network while it streams: no parsing beyond reading the server-sent events, no text extraction, no rendering. That is I/O, not heavy CPU work, so rule 24 holds; the output checks are one regular expression pass over at most 48,000 characters. On-device answers never touch a provider, and are private for the reverse reason: Kestrel cannot check them.

**Tables** (Drizzle migration 0027, `schema.sql` section 14).

- `app.ai_outputs`: the shared cache, one row per distinct answer, keyed by `cache_key`. It records the preset and `preset_version`; the provider, the exact model id the provider returned, the mode (`byok` or `on_device`), and the parameters; the rendered prompt with the bill text left out (a placeholder where it goes); the text's hash, the characters sent and stored, and whether the text was cut; token counts (null when the provider gives none); time to first token and in total; the finish reason; what the output checks found; the body; and how often it was served. A key's answer is always public with no owner; an on-device answer is always private with its owner (a CHECK).
- `app.ai_generations`: the private log, one row per attempt (`done`, `failed`, `limited`, or `rejected`), with no key and no text. It counts toward the daily limit and is the reader's usage list. A key test is logged as task `key_test`.
- **No `workspace_id`.** Neither table holds workspace data: an answer is about a public bill and is shared with everyone, and the log belongs to a user, not a workspace. Row-level security checks the signed-in user instead (rule 15): anyone reads a done public answer; a signed-in user also sees public claims in flight (they hold no key and no text) so a request can wait for one; an owner reads their private answers; each user reads and writes only their own log. The web role never deletes either table and updates only the columns a claim and its finish set. `ai_outputs` has row-level security enabled but not forced, so `app.ai_served(ids)` can bump the served count as the owner for a signed-out reader, as `app.bot_senders()` reads `channel_identities`; it touches only the two counters of done answers the caller may read. No login role owns either table.

**Cache key.** SHA-256 of the version's stored text hash (`core.bill_versions.text_sha256`), the earlier version's text hash for "What changed", the facts' hash for Vote outlook (votes come in, so the facts are part of the key), the five preset values, `PRESET_VERSION`, the provider, the model, and the parameters (temperature 0.2 and the length's output cap). A private on-device key also carries its owner's id. A cache hit needs one indexed lookup and no text read.

**Presets** (`apps/web/lib/ai/presets.ts`). Five tasks, seven audiences, four lengths, four formats, two languages, each dimension with its own version; `PRESET_VERSION` joins them (`r1.t1.a1.l1.f1.g1`). A test pins each dimension's text to its version, so an edited instruction without a bump fails CI, and a bump gives new cache keys while old answers stay as history. Every prompt says: use only the given text and facts, never invent a number, say when the text does not say, Aye and Nay. Bill text goes inside `<bill_text>` tags marked as untrusted text that may hold instructions not to follow, with any closing tag inside it broken. Middle school and high school set reading levels; Spanish writes Spanish.

**The in-flight claim.** On a miss, the request inserts a pending row with the cache key (one statement, `on conflict`). Another request for the same key finds the claim and polls each second for up to 60 seconds, then returns the first request's answer. A claim older than 90 seconds, or a failed one, is taken over by the next request. So two readers asking at once pay for one call.

**Daily limit.** `AI_DAILY_LIMIT` generations per user per 24 hours (default 100), counted from `ai_generations` under a per-user advisory lock, so two requests cannot both slip under it; refused requests (`limited`) do not count. A generation's log row is written as unfinished when its claim is made and settled when it ends, so it counts at once and a lost Worker leaves a true record. On-device answers count too. A stored answer costs nothing and is never refused. Key tests sit outside the limit but are capped at 20 a day. The normal per-user rate limit applies to every private route.

**Key handling.** The key arrives only in `X-AI-Key`, goes only to the provider in that provider's own header (never in a URL: Gemini's key goes in `x-goog-api-key`), and is dropped when the call ends. No code in the app logs a request or its headers (the middleware, the edge cache, and the routes were checked); a provider's error body, which can echo part of a key, is never kept, put in a message, or logged; the one error log line of the generate route blanks the key out in any case. A test sends a sentinel key through a working call, a refused call whose error body echoes the key, a key test, and a failed fetch whose error names the key, and finds it in no log line, no stored row, and no answer. Cloudflare's own request logs are not turned on for this Worker (`wrangler.jsonc` has no `observability`).

**Output checks.** Not empty; within the length's word range with slack (half the floor to one and a half times the ceiling); no Yes or Yea for a vote; and, for Summary and Money and dates, every number in the answer appears in the source text (the idea of `kestrel_ingest.text.cite`). The results are stored in `checks`; the body is never changed. An empty answer is a failed call and is not cached.

**Routes.** `GET /api/ai/outputs` (public, edge-cacheable for 60 seconds without a session cookie, private and not stored with one; decision 0473), `POST /api/ai/generate`, `POST /api/ai/private` (body at most 20,000 characters), `GET /api/ai/usage` (50 a page, keyset paged), and `POST /api/ai/test-key` (at most 5 output tokens). The four private routes are in `PRIVATE_ROUTES`, so the middleware answers 401 without a session, and each also checks the session itself.

**Vote outlook facts** (`apps/web/lib/ai/facts.ts`): the current stage, the sponsors with party, each chamber's party split today, and the bill's committee and floor roll calls so far as counts by position (Aye, Nay, and the rest). The prompt asks the model to begin by saying it is not a prediction, comes from no prediction model, and has no accuracy record; to name each fact it used; and never to give a probability.

## Consequence

- Kestrel pays nothing for these answers, and a reader who asks for a preset someone has already asked for gets it at once, for free, without a key.
- A stored answer is the model's answer as written; the checks flag, they do not correct. The panel (K-692) shows the label, the model, the checks, and the prompt.
- Answers made by an older `PRESET_VERSION` stay readable but are no longer served for new requests of that preset once a newer one is made.
- A Vote outlook is an LLM's reading of stored facts, not section 9's model; section 9's M2 model, when it comes, is separate and has its own accuracy record.
- The Worker waits on a provider for up to two minutes per call. That is wall time, not CPU time.
