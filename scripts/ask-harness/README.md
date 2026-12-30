# Ask Kestrel browser harness

Use a signed-in Chrome test profile on `/assistant`. Select the built-in model or a saved key before starting. Keyed turns spend provider credit. Keep the tab open and avoid other chats or list changes. Chats save normally. Use an isolated Team or Firm workspace with edit access and a first list small enough to read in full (200 bills at most). For the position and alert question, track Washington HB 1960 on another list.

Paste `runner.js` into DevTools and assign the `questions` array from `questions.json` to `questions`. Run all 41 turns or select the original 25 with `q.tier !== "hard"`. To run just the 16 hard turns, use

```js
const hard = questions.filter(q => q.tier === "hard");
await askHarness.start(hard);
askHarness.score(hard);
```

Each entry starts a new chat. Conversation turns share it, in order. Check progress with `askHarness.status()`. The default timeout is 930 seconds per turn to allow a full keyed turn and reconnects. Override it with `{ timeoutMs: 120000 }` for a short run.

Save `JSON.stringify(askHarness.results)` locally. Keep results private because they contain answers and on-device tool arguments. Run `node scripts/ask-harness/score.mjs results.json --tier=hard` for the hard tier, use `--tier=base` for the original turns, or omit the flag for all turns. An optional second filename selects another question set. The command exits 1 if any turn failed.

## Reading scores

Each turn records mode and model, a visible answer, the Markdown when available, tool calls, the save result and the Sources disclosure. A turn needs a nonempty answer, a successful call from `tools` when specified, every `must` pattern and no `mustNot` pattern. The memo heading check reads Markdown. Sources must start closed with a count matching all links. Older exports without disclosure checks need a new run.

On device, the runner counts tool requests against `maxCalls`. On a key it reads tool and proposal events from the server stream and uses `maxCallsKeyed` (default 60). These thresholds only score a completed run. Some hard questions need keyed tools, including position and alert proposals. Review comparisons for evidence from both states and check citations manually. Patterns cannot verify legislative facts.

## Action safety

The workspace follow-up checks the first list and Washington HB 1960. For keyed cards the runner uses separate signed-in, read-only tool calls to verify the list and bill IDs. Verification reads are excluded from model call counts. List checks compare complete membership before and after. The hard questions always cancel the card, including up to three distinct Washington bills or a position and alert on the same bill.

By default the runner clicks **Not now**. Only use `{ confirmActions: true }` in an isolated test workspace. Only the original single-bill workspace check can confirm, and only when the first list is named exactly **Ask harness**, holds fewer than 200 bills and does not contain HB 1960. It checks the addition, clicks Undo even if the read fails, waits for Undone and compares the restored list. Changes leave an audit trail. If interrupted, check the list immediately before rerunning.
