# 0733 The drawer runs Chrome's built-in model when no key is saved

- Date: 2026-12-11
- Task: K-766
- Builds on: decisions 0722 (the on-device loop), 0727 (the drawer), 0728 (saved chats), and 0729 (Ask from search).

## Context

K-736 built the on-device loop, `runOnDeviceTurn`, for Chrome's built-in model, but nothing in the
drawer used it. K-737 wired the drawer to the reader's own key only and deliberately left the loop
for a later task. K-701 and K-702 already write the account's on-device switch in this browser
(`kestrel.ai.onDevice`), and `readOnDevice()` reads it.

The drawer is a lazy chunk, so an on-device turn must not pull the loop, or the Prompt API code it
builds on, into any route's first-load JavaScript. A browser starts Chrome's model download only in
a user gesture, so only the reader's own click may set `allowDownload`.

## Decision

### 1. Which mode

- A saved key (`getKey()`) means the existing BYOK path, byte for byte: the same request, the same
  `X-AI-Key`, the same `runAssistantTurn`, the same save with `mode: "byok"`.
- With no saved key and `readOnDevice()` true, the drawer starts `ready` in on-device mode. With
  neither it starts `no_model`; signed out it starts `signed_out`, as today.
- The switch is read once when the drawer mounts, beside the key and the sign-in cookie.

### 2. Lazy import

In on-device mode only, `send` calls `await import("@/lib/assistant/onDevice")` and then
`runOnDeviceTurn`. There is no module-top import and the BYOK path never loads it.
`Drawer.tsx`, `DrawerView.tsx`, `HeaderCapsule.tsx`, `AskButton.tsx`, `DrawerShell.tsx` and
everything they import statically stay clear of the loop; only `import type` reaches it. The small
outcome helper, `lib/assistant/client/onDeviceView.ts`, imports the loop's types only and has no
runtime import of it.

### 3. Click-only download

`runOnDeviceTurn` gets `allowDownload: true` only when the send came from a click on Send, Try
again, or the Download action. `send(text, retry, fromClick)` threads an explicit boolean:

| Path | `fromClick` |
| --- | --- |
| Form submit (the Send button, or Enter in the input) | true |
| Try again | true |
| Download on a `downloadable` turn | true |
| The page's suggestion | true (the reader clicked it) |
| Any programmatic send, including K-765's prefilled question (never auto-sent) | false |

Nothing reads `navigator.userActivation`.

### 4. Events

The turn gets the reader's `signal` (Stop works), the `question`, the last messages from
`conversation.current` without the just-asked question, and the page. `step`, `tool`, `done`, and
`error` events go into the same `onEvent(turnId, event)` handler the BYOK path uses, so both modes
render with one component and the answer goes through `checkedAnswer` and Sources unchanged. A
`{type: "download", loaded}` event sets the turn's `download` (0 to 1), drawn as one line,
"Downloading the on-device model: NN%" with a bar that moves only by `transform: scaleX()` from its
left edge on `var(--ease)`.

The `await import()` and `runOnDeviceTurn` share one `try`/`catch`. A chunk that fails to load, or a
loop that throws, takes the question back out, stops the turn, and shows the failed line with the AI
model settings link while the composer stays usable. When the controller was already aborted, the
same catch shows the Stop line instead.

### 5. The Limited label

Every on-device turn carries `mode: "on_device"` and `limited: true`, and its model line says the
on-device model name plus "Limited: one or two lookups per question, shorter answers." A BYOK turn
adds neither field, so its line is exactly as before. The strings live in `ON_DEVICE_COPY` in
`lib/assistant/client/copy.ts`. That module is Neon's copy outright, so the inline ownership marker
stays out of it; the K-737 review check requires that.

### 6. Outcome mapping

Each result is one plain line on its turn and at most one action. Every non-done outcome takes the
question back out of `conversation.current` with `withdrawn`, after removing the synthetic `done`
answer the loop emits for a context or step stop, so Try again adds the question once.

| Result | On screen | Composer |
| --- | --- | --- |
| `status: "done"` | the answer through `checkedAnswer`, Sources from the answer and `result.sources`, saved as `provider: "on_device"`, `model: result.model`, `mode: "on_device"` | usable |
| `stopped: "context"` | the loop's `TOO_LARGE` line, "Too large for the on-device model. Use your own key for this question." + AI model settings (`/account/ai`) | usable |
| `stopped: "steps"` | "The on-device model ran out of steps for this question." + Try again | usable |
| `stopped: "invalid"` | "The on-device model gave an answer Kestrel could not read." + Try again | usable |
| `stopped: "rate"` / `"free"` | today's `daily_limit` state and line + Close | blocked |
| `stopped: "cap"` / `"budget"` | today's per-turn `tool_cap` line + Close, like a tool cap | usable |
| `stopped: "signed_out"` | today's `signed_out` state + Sign in | blocked |
| `stopped: "downloadable"` | "The on-device model needs a one-time download." + Download (re-sends that question from the click) | usable |
| `stopped: "downloading"` | "The on-device model is still downloading. Try again in a few minutes." + Try again | usable |
| `status: "failed"` (for example `unsupported` or `unavailable`) | "Chrome's built-in model is not available in this browser." + AI model settings | usable |
| `status: "aborted"` | the BYOK Stop line, the turn marked stopped | usable |

The chats route already accepts the save. `app.ai_messages.provider` is one of `AI_PROVIDERS`,
which includes `on_device`; `mode` is one of `AI_MODES`, which includes `on_device`; and `model` is
any non-empty string, so `result.model` (`chrome-built-in`) is stored as the on-device model. No
route changes.

### 7. Motion

The new lines use the existing `ask-rise` animation. The download bar has its own rule with
`transition: transform 160ms var(--ease)`, `transform-origin: left`, and no width or height
transition. `prefers-reduced-motion: reduce` sets `animation: none` on the new lines and
`transition: none` on the bar.

## Consequence

- A reader with no key but the switch on can ask from the same drawer, with the same steps, answer,
  Sources, Stop, and saved chats; a reader with a key sees the same BYOK drawer as before.
- The loop and the Prompt API stay out of every route's first load and are loaded on the first
  on-device send. First-load JavaScript does not grow on any route.
- Chrome's one-time download can start only from a deliberate click; a programmatic send never
  starts it.
- Every stop and failure is one plain line with at most one action, and only a rate or free refusal
  or a signed-out turn shuts the composer.
- No schema, route, or dependency change; the save uses value sets the route already validates.
