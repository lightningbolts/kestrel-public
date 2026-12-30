# 0935 The assistant draws charts in the chat

- Date: 2026-12-25
- Task: K-1071. Builds on decisions 0713 (result handles), 0718 (the turn loop), 0728 (saved chats), and 0934 (topic readings).

## Context

The owner asked for the assistant to make its own visualizations inside the chat. A model that writes chart code or types figures into a chart can draw numbers that no record holds, and code from a model must not run in the page.

## Decision

1. **A chart is data, not code.** `show_chart` takes a kind (bar, line, map, table), a title, and rows. Kestrel's own components draw it. Nothing the model writes is run or read as HTML.
2. **Only figures a tool returned.** The model names a result handle and its columns, and the server reads the rows. From a result too small for a handle, it may copy rows, and each value must appear in this turn's tool results. Computed figures must come from `query` or `run_code`. The check proves that a copied figure was returned, not that the model put it beside the right label, so a handle is always the better source.
3. **The same rules as every other chart.** Fewer than 20 bills shows a table. Party colors are for parties only. A row links only to a page a tool returned. Every chart shows its date and says when its result was cut short.
4. **Maps are the dashboards' map,** one value or one answer a state. The browser that cannot draw it shows the table.
5. **`get_topic_law`** gives the assistant the readings of decision 0934, so it can answer how states differ. The chart carries the notice that an AI model read the laws, and the date they were read.
6. **Charts are saved with the answer,** in the message's `checks` JSON, so no migration was needed. They are checked again when read, and the Markdown download writes them as tables.
7. **The reader's key only.** The on-device model gets neither tool: its context is too small to choose columns reliably.

## Consequence

- An answer holds at most six charts. A chart reads no database and does not count toward the daily calls.
- The guidance lives in the tools' descriptions, so the pinned system prompt did not change.
- A new kind of chart needs a branch in `chartBuild.ts` and in `ChatChart.tsx`.
