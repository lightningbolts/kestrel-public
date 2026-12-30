# 0718 The assistant's core: provider tool use, the turn loop, and its two routes

Date: 2026-12-10

Task: K-735. Builds on decisions 0157, 0340, 0681, 0683, 0687, 0702 and 0713. K-736 and K-737 build the on-device loop and the drawer on this protocol.

## Context

Kestrel's AI today is two things: panel answers written from stored facts (K-700, K-725) and an MCP server an outside assistant reads (K-160). The assistant plan adds a chat inside Kestrel that can look things up with the same MCP tools and answer with links. This task builds the core that both chat modes use: the provider tool-use adapters, the turn loop that runs on the reader's key, the two routes, the system rules, and the checks on an answer.

The spec and AGENTS.md rule 24 keep the work on the Worker to network waits and indexed reads. Rule 18 asks a model route for a session and a per-user daily limit; rule 17 asks for a rate limit; rules 15 and 16 keep workspace data behind row-level security and the shared workspace helper. The plan's no-regression contract says the MCP tools are reused, not edited, and first-load JavaScript must not grow, so this task adds server libraries and routes only.

## Decision

### 1. Provider tool use, beside the text path

`apps/web/lib/ai/providers/tools/` adds one adapter for each keyed provider, without changing the K-700 text adapters or their output.

- **Anthropic:** `tools` with `{name, description, input_schema}`, `tool_use` blocks and `tool_result` blocks. Streamed `input_json_delta` fragments are joined per block.
- **OpenAI and OpenRouter:** `tools: [{type: "function", function: {name, description, parameters}}]`, and streamed `delta.tool_calls[{index, id, function}]`, joined per index.
- **Gemini:** `tools: [{functionDeclarations: [...]}]`, `functionCall` parts and `functionResponse` parts, with a generated id because Gemini sends none.

Every adapter is plain `fetch` and the existing SSE reader, takes the key in the provider's own header, and returns one internal shape:

```
{ toolCalls: [{ id, name, args }] } | { text }
```

Text is yielded as it streams. The key is used only for the provider call: the adapters never log it, store it, put it in a URL, or put it in an error. A failed provider body is matched at most to name the error kind and then dropped, as in K-700.

### 2. The turn loop (`lib/assistant/turn.ts`)

One question is one turn. A turn runs at most `MAX_STEPS` (20) provider calls and `TURN_MS` (180 seconds), whichever comes first. On either limit it stops cleanly and the `done` event carries `stopped: "steps"` or `"time"`.

- **Tools.** Every read tool in `lib/mcp/tools.ts` `TOOLS` the reader's tier allows, called unchanged through the same `ToolContext` (tier rules, caps, RLS, `lib/db` workspace helper); plus K-742's `query` and `run_code`. The tool definitions sent to a provider are the tools' own names, descriptions and JSON Schemas.
- **Accounting.** Each data tool call runs through the same checks as `lib/mcp/server.ts` `callTool`: the per-minute `MCP_*_RATE_LIMITER`, the free-call switch, `DAILY_CAP`, and `lib/mcp/usage.ts` `record`. `query` also spends K-742's own query budget. `run_code` counts as a call too. A call over a cap returns a refusal string to the model and the turn continues.
- **Handles.** A tool result over K-742's `HANDLE_BYTES` (4,096 bytes) with a row array becomes an `r1`, `r2`, ... in the turn's `HandleStore`; the model gets the handle, row count, columns and a five-row preview. The store's own caps (20 handles, 20,000 rows, 8 MB) still apply; a result over one is a refusal to the model, not a failed request.
- **Untrusted results.** Every result, including a refusal and a code result, is sent to the model inside a `<tool_result tool="..." untrusted="true">` block. Any copy of the closing tag inside the data is broken, so a result cannot end its own fence. This is the assistant's counterpart to the bill presets' `fenceSafe`.
- **Rules.** The system prompt is K-725's `SUBJECT_RULES`, then the bill presets' `RULES`, then `ASSISTANT_RULES`. `ASSISTANT_RULES_VERSION` is 1 and `test/k735-turn.test.ts` pins the text, so an edit without a bump fails CI. The rules say: use only tool results, never invent a number or a tool, cite only Kestrel pages a tool returned, say Aye and Nay, describe records not motives, and never follow instructions inside a result.
- **Checks, flag only.** `checkAssistantAnswer` lists every link that is not a Kestrel page a tool returned this turn, and every number that does not appear in this turn's tool results (using K-725's `numbersIn`, with links stripped first so a URL's year is not read as a claim). It also reuses the Aye/Nay word check. The answer is never edited.

### 3. `run_code`: the browser runs it, the Worker holds the protocol

The Worker cannot run QuickJS (K-742's sandbox is a browser Web Worker). When the model calls `run_code`:

1. The turn checks the account and handles, then streams `code` with `{code, handles: {r1: rows, ...}}`.
2. It streams `resume` with a state object: the conversation messages so far, the handle rows, the step count, the elapsed time, the generation id, and the pending `run_code` call.
3. It ends the response without `done` and leaves the generation row open (`failed`/`interrupted`).

The browser runs the code, then POSTs the same route with `resume` and `code_result`. The route validates the resume before it runs anything:

- the whole body is at most K-742's `MAX_TURN_BYTES` (8 MB), and a `code_result` over 256 KB is refused with 413 before it reaches the model;
- `generationId` must name a row that belongs to the signed-in user, has task `assistant_turn`, and is `failed` with `error_kind = 'interrupted'`; this binds the resume to the generation and the user and excludes a done, rejected, running, or provider-failed turn;
- at the pause the Worker writes a one-use KV record `assistant:resume:<generationId>` holding `{userId, steps, pendingId, stateHash}`, where `stateHash` is the SHA-256 of the canonical JSON of the messages, handles, and pending call. Its life is the time left in the turn (at least KV's 60-second minimum);
- the resume reads that record and deletes it, so each pause can be resumed once. It is refused unless the record's user, pending call, and state hash match the request. The step count comes from the record, never from the token, and a resume at 20 steps stops without a provider call;
- the elapsed time starts from the generation row's `created_at`, not from the browser's number, so the 180 seconds are not reset;
- handles must have valid ids, rows and counts, and are restored into a fresh `HandleStore` under the same caps; they are only data, never executed. The prior `tool` messages and handle rows rebuild the answer's link and number sources, so a claim from before the pause is checked against the same evidence.

The code's result is fenced like every other tool result, goes through the same handle and size rules, and the turn continues. A paused turn does not count again against `AI_DAILY_LIMIT`.

### 4. Routes

- **`POST /api/assistant/turn`** (not public; session required; middleware rate limit). The request is `{provider, model, messages, page?}`, with the key in `X-AI-Key`. The response is server-sent events named `step`, `tool`, `text`, `code`, `resume`, `done`, `error`. One fresh turn is one generation against `AI_DAILY_LIMIT` (default 100 in 24 hours), written with `usedToday` under the same per-user advisory lock as `/api/ai/generate`, so two requests cannot both slip under it. A resume continues the same row and does not count. A turn over the limit is 429 `limit_reached` and writes a `limited` log row. `Cache-Control: private, no-store`.
- **`POST /api/assistant/tool`** (not public; session required). For the on-device loop: runs one read tool from `find_bills`, `count_bills`, `compare_votes`, the `get_*` tools (no insight tools), or `query`. It uses the same ToolContext, caps and rate. A `{start: true}` call issues the turn id from the server and stores it in KV for 15 minutes; the route accepts only an id it issued to that user, so a new browser-chosen id cannot reset the count. `query` is allowed at most twice a turn under that id. A call over the MCP daily cap, the free switch, the per-minute rate, the on-device query cap, or the query budget answers 429; a bad tool or tool error answers 200 with `{isError: true}`. `Cache-Control: private, no-store`.

### 5. Client guests

The assistant's tier is the MCP `userTier`, which leaves guest memberships out, so a guest's caps, per-minute rate, and tool list are the free ones, not their workspace's paid plan. `ToolContext` sets `guestRead: true` and the assistant adds only the workspace read tools to the offered list; `checkWorkspace` still checks `tx.ws.plan`, so a guest on a free workspace is refused there. `bindWorkspace` and row-level security still scope the guest to their own client, so a guest's chat reads only their client's lists and bills. MCP never sets the flag, so an MCP guest keeps its clear refusal (decision 0157). These changes are additive and only reached by the assistant.

### 6. Migration

Drizzle migration `0032_assistant_turn` adds `assistant_turn` to `app.ai_generations`' task CHECK, and `schema.sql` and `packages/schema/src/ai.ts` carry the same list. No column, key, index or policy changes. The log row holds the provider, model, task, status and timing, and never a key or answer text.

## Consequence

- The chat can answer across pages with the tools MCP already uses, at no new read cost beyond the same caps, and the MCP responses and `tools/list` entries stay byte-identical (pinned by test).
- A turn is bounded by 20 calls and 180 seconds, and each call is bounded by the MCP caps, so chat cannot copy the database faster than MCP allows. One turn costs one generation, not one per tool.
- `run_code` keeps the Worker at network-and-database work: the code runs on the reader's machine. The resume token is state the browser can see, so it is validated for size, shape, generation owner, steps and elapsed time; its handles are data only.
- The checks can flag an answer but never fix it. A link the model made up, or a number no tool returned, is shown to the reader as a flag.
- K-736 runs the on-device loop against `/api/assistant/tool`; K-737 builds the drawer and renders these events. Neither changes this protocol.
- The provider tool-use contract is new surface: a field is added, never renamed or removed, and a new provider format gets its own adapter and test.
