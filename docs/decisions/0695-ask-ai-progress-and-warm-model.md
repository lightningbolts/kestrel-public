# 0695 Ask AI progress lines and a warm on-device model

## Context

The owner reported a blank white box for about 17 seconds after Generate in the Ask AI panel (K-701, decision 0682). Every answer stored so far (`app.ai_outputs`, four rows on 2026-12-09) was written by Chrome's built-in model, with its first word at 16.3 to 24.0 s and the rest 1 to 4 s after. In the owner's Chrome, with the model already loaded, the same panel on NY A 10030 took 0.4 s for the text, 0.85 s to start the session, and 1.5 s to the first word: 2.8 s in all. The slow runs are Chrome loading its model after the browser has been idle. Kestrel cannot make that load faster, and the panel showed an empty answer box (`.ask-ai-stream` with no text) for all of it. The design spec does not say what a panel shows while a model starts, or when a browser model may be started.

## Decision

- **No blank state.** The placeholder's status row says the panel is loading, the status row says it is checking for saved answers while they are read, and until a run's first words arrive its answer box shows the step it is on and the whole seconds since Generate: for the reader's key, waiting on the named model; for Chrome's model, getting the bill text, starting the model, downloading it (with Chrome's percentage), then reading N words of text. The first words replace the line and stream as before. All lines sit inside the frames decision 0682 fixed, so nothing moves.
- **Warm on-device session.** When the panel comes within 400 px of the screen (the same trigger as the saved-answer read) and the reader has turned on Chrome's built-in model, the panel starts one session with the chosen preset's instructions in the browser's idle time, but only when Chrome reports the model `available`: never a download, which Chrome lets start only on a click. Generate uses that session if its instructions match, and destroys it after the run; a new preset lets the old one go and starts another; leaving the page lets it go. This moves the model load ahead of the click for the readers who chose this model. It reads nothing from Kestrel (the instructions depend only on the preset) and costs nothing on the server.
- **Timeout.** A run with no progress (a step change, download progress, or words) for 90 seconds is stopped and says how long it waited and that nothing was saved, with Try again. The server's 120 s provider cap (decision 0681) is unchanged.
- **Retry.** A failed read of saved answers says so with Try again, which reads again. After a failed or timed-out run the Generate (or Run my model) button reads Try again.

## Consequence

- A reader always sees what the panel is waiting on and for how long. A cold on-device model still takes as long as Chrome needs, but for a reader who already has the panel in view, it usually loads before the click.
- A reader with Chrome's model turned on holds one model session while a bill page is open, even without clicking Generate. Readers who never turned it on are not affected.
- No route, table, or server read changed. LLM routes keep their session and daily limit (rule 18).
