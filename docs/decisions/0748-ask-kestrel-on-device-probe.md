# 0748 Ask Kestrel probes for Chrome's model, honest download line, 500-step turns

- Date: 2026-12-11
- Task: K-769
- Builds on: decisions 0722 (the on-device loop), 0727 (the drawer), 0729 (Ask from search), and 0733 (the drawer's on-device mode).

## Context

K-766 let a reader with no key use Chrome's built-in model only by turning on the account switch
(`kestrel.ai.onDevice`) first. The owner wants the drawer to find the model for itself: when Chrome
has it, chat runs on it with no API key and no "Add an API key" wall. The model picker should default
to the on-device model when there is no key and to the key when there is one.

Two smaller problems came with that. Chrome fires `downloadprogress` 0 and 1 even when its model is
already on disk, so a turn that needed no download still showed "Downloading the on-device model:
100%". And the plan's four on-device steps and 20 keyed steps are too few for a lobbyist's
multi-record question.

## Decision

### 1. A probe, not a switch

`lib/assistant/client/onDeviceProbe.ts` exports `probeOnDevice()` and the one shared
`ON_DEVICE_LANGUAGE_OPTIONS`. The probe reads `globalThis.LanguageModel.availability()` with those
options and returns `"available"`, `"downloadable"`, `"downloading"`, or `"unavailable"` (also for a
missing global or a throw). It never calls `create()`, so opening the drawer never starts a
download. The on-device loop imports the same options, so the state checked is the state created.

### 2. Which mode

Signed out is `signed_out` as before. Signed in:

- A saved key is BYOK by default, byte for byte the existing path.
- With no key, the drawer probes once on mount. Available, downloadable, or downloading means
  `ready` in on-device mode, with no API-key line. Unavailable means today's `no_model` wall.
- While the probe is pending the drawer is in a new `probing` state: the composer is disabled and
  keeps its size, with no wall and no line, so nothing shifts when the answer arrives.
- `readOnDevice()` true still means on-device immediately, before the probe answers. If the probe
  then says unavailable, the switch's choice stands and the loop reports its own failure, exactly as
  K-766 behaved; the probe makes the switch optional, it does not remove it.

### 3. Model picker

When a key is saved and the probe is not unavailable, the composer shows one native `<select>` at
the existing small control height. Its options are "Your key: <provider label>" and "Chrome's built-in
model"; it defaults to the key. The choice lives in drawer state only, never storage. Each turn keeps
the existing `mode` field, so a switched turn saves as `on_device` and a keyed turn as `byok`.

### 4. An honest download line

The loop emits a `download` event only when the availability read at the start of that turn was
`"downloadable"` or `"downloading"`. A download still needs `allowDownload` from the reader's click.
The event carries its availability, and the drawer draws no progress line for an `"available"` turn;
the line also clears when the turn's first `step` arrives.

### 5. 500 steps, same caps

`MAX_STEPS` on the key path, `ON_DEVICE_MAX_STEPS` on Chrome's model, and the saved-message step cap
in `lib/assistant/history.ts` are all 500, from one shared `ASSISTANT_MAX_STEPS`. `TURN_MS` stays
180 seconds; the per-turn query cap, the K-742 byte and cost caps, `DAILY_CAP`, and the per-minute
rates are untouched. A resume token's message-count bound follows the step cap (500 steps add an
assistant and a tool message each), while its 8 MB byte cap stays as it was. The on-device loop keeps its context bounded: before each prompt, when the
session reports `inputQuota`/`inputUsage` and can measure the prompt, it stops with the existing `context` reason instead of
overflowing. Tool results stay cut to `ON_DEVICE_RESULT_CHARS`.

### 6. Fewest steps
`ASSISTANT_RULES` gains one sentence for both paths: use as few steps as you can, look up only what
the question needs, and answer as soon as the results are enough. `ASSISTANT_RULES_VERSION` moves to
2 and only its pin test moves. The key path's system prompt (`keyPathSystemPrompt`) adds one more
line: independent read tools go together in one step, because the providers take several tool calls
in one response. The on-device protocol takes exactly one tool a step, so that line is never in its
prompt, and the protocol text and `ON_DEVICE_PROTOCOL_VERSION` (1) are unchanged. The bill-version
presets, `RULES`, `SUBJECT_RULES`, and `PRESET_VERSION` are byte-identical.

## Consequence

- Plan 3.1's "20 steps on the reader's key and 4 on Chrome's model" is 500 for both (owner,
  2026-12-11). Time, query, and cost caps are unchanged.
- A reader with no key and Chrome's model asks without visiting the AI settings page; a reader
  without either still sees the same one-line wall.
- The first-load JavaScript stays flat: the probe is a tiny static module in the lazy drawer chunk
  and imports neither the loop nor QuickJS.
- No schema, route signature, or dependency changes.
