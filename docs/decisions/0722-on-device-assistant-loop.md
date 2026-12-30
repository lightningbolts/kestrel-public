# 0722 The on-device assistant loop

Date: 2026-12-10

Task: K-736. Builds on decisions 0681, 0683, 0713, 0718 and the assistant plan section 3.1, 3.2, 3.5 and task 2. K-737 wires the loop into the drawer.

## Context

K-735 built the assistant's core for a reader's own key: provider tool use, the turn loop, and `POST /api/assistant/turn`. Its on-device counterpart was left as a route, `POST /api/assistant/tool`, that runs one read tool per call. Chrome's built-in model has no provider tool-calling format: it takes one prompt with an optional JSON `responseConstraint`, has a small context, and is poor at long multi-step work. The plan gives it a smaller tool set, four steps, and the same grounding rules, untrusted fencing, handle behaviour and checks as the keyed loop.

The plan's no-regression contract keeps first-load JavaScript flat and the MCP output byte-identical. The drawer is a separate task (K-737), so this task adds browser-side library code and one additive field on an existing route, and no page imports it.

## Decision

### 1. The JSON protocol (`lib/assistant/onDevice/protocol.ts`)

The model answers each step with exactly one JSON object:

```
{"tool": "<name>", "args": {...}}   or   {"answer": "<markdown>"}
```

- `onDeviceResponseConstraint(toolNames)` is the schema passed to the Prompt API: a top-level object with an `anyOf` of the two shapes, `tool` an enum of the allowed names, `args` an object, and `additionalProperties: false` on each branch.
- `parseStep(text, allowedNames)` is strict. It tolerates surrounding whitespace and one ```json fence. It returns a tool step, an answer, or `invalid` with a short reason. An unknown tool name, non-object arguments, extra keys, an empty answer, a non-JSON string, or an object that is neither shape is invalid.
- `onDeviceSystemPrompt(tools, page)` starts with K-735's `assistantSystemPrompt(page)` unchanged, then the protocol prose and one line per tool: its name, its description's first sentence, and its argument names with types. The full description and JSON Schema never go in, because they do not fit the small context. The protocol text is version 1 and `test/k736-protocol.test.ts` pins its hash, like `ASSISTANT_RULES_VERSION` in K-735.

### 2. The loop (`lib/assistant/onDevice/loop.ts`)

`runOnDeviceTurn(input, deps)` runs in the browser and is testable with stubs.

- **Input:** the question, the last few history messages (capped to six, 2,000 characters each), the page, an optional abort signal, and `allowDownload`. The browser needs a user click to download Chrome's model, so a `downloadable` or `downloading` browser without `allowDownload` returns that state without requesting anything.
- **Dependencies:** the `LanguageModel` global shape (`availability`, `create`, and a session with `prompt(input, {signal, responseConstraint})` and `destroy`), `fetch`, a clock, the page origin for the link check, and the `onEvent` and `onDownload` callbacks. Nothing else is reached.
- **Flow:** check availability, then `POST /api/assistant/tool {start: true}` for `{turn, tools}`. Create one session with the system prompt as its initial prompt (plus capped history). Run at most `ON_DEVICE_MAX_STEPS = 4` steps. Each step is one `session.prompt` with the response constraint. A tool call goes to `POST /api/assistant/tool {turn, name, args}`; its result is fenced by K-735's `fenceToolResult` and becomes the next prompt. An answer ends the turn.
- **Tools:** the loop uses only the names and argument names in the `tools` list the route returned. An argument name a tool does not declare is refused before the route is called, and the refusal is fed back to the model. `run_code` is never offered on device.
- **Results:** a result over K-736's reused `HANDLE_BYTES` with a row array becomes `r1`, `r2`, ... in a browser-side `HandleStore`; the model gets the handle, row count, columns, and a five-row preview. Any one fenced result is cut to `ON_DEVICE_RESULT_CHARS = 6,000` characters, with the cut stated in the text.
- **Refusals:** a `429` ends the turn with its reason (`rate`, `cap`, `free`, or `budget`); a `401` is `signed_out`. A `{isError: true}` tool answer is fenced and fed back to the model.
- **Limits:** a fourth step with no answer stops with `stopped: "steps"` and the answer text `TOO_LARGE`: "Too large for the on-device model. Use your own key for this question." An invalid step gets one corrective re-prompt, which counts as a step; a second invalid step stops with `stopped: "invalid"`.
- **Context stop:** a `QuotaExceededError` from `prompt()`, or a next prompt that would exceed the session's reported `inputQuota`, stops with `stopped: "context"` and the same `TOO_LARGE` answer, emitted as a `done` event with no `stopped` field; it is not a failure.
- **Abort and cleanup:** the signal aborts the session prompt and every fetch. The session is destroyed in `finally`. An aborted turn returns `aborted`.
- **Events:** the loop emits K-735's `TurnEvent` shapes (`step` with `maxSteps: 4`, `tool`, `done`, `error`) so the drawer renders both modes with one component. It adds one event, `{type: "download", loaded}`, for Chrome's download progress.
- **Checks:** `checkAssistantAnswer` runs on the answer with the URLs and result text this turn collected, and with the page origin. It flags and never edits.
- **Result:** `{status, answer?, checks?, steps, sources, stopped?, model: ON_DEVICE_MODEL, mode: "on_device", limited: true, availability}`, where `steps` is one plain line per tool step ("Searched bills: wa", "Read HB 1217"). `availability` repeats what the browser reported, including the states that end a turn before any request.

Nothing is stored or sent anywhere except the tool route. The question leaves the browser only in the argument text the model itself chose.

### 3. The tool list comes from the server

The browser cannot import `lib/mcp/tools.ts`, so the tool route is the single source of truth. The `{start: true}` response gains `tools`, `toolDefsFor(tier, true, false)` mapped to `{name, description, inputSchema}`. `turn` is unchanged, the field is additive, and the K-735 route test passes unchanged. The browser uses that list for the prompt, the enum, and the unknown-argument check.

### 4. Public surface

`lib/assistant/onDevice/index.ts` re-exports the loop, the constants, and the types. The drawer imports it lazily in its own chunk (K-737), so no page's first-load JavaScript changes.

## Consequence

- On-device chat runs on the reader's machine with no Kestrel model cost. It is always labelled limited: four steps, one tool a step, a short context, and a plain `TOO_LARGE` answer when the question does not fit.
- The model sees the same rules, untrusted fences, handles, and checks as the keyed loop, so an injected instruction in a bill cannot end its fence or make the loop call a tool the model did not choose.
- The refusals, stops, and availability states are explicit results the drawer can render, rather than exceptions.
- The tool route's start response is a small additive contract; MCP's `tools/list` and every existing response are unchanged.
- K-737 owns the drawer, the download click, the "limited" label, and the Stop button. This task changes no component and no page.
