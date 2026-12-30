# 0996: A Track or Follow button never waits for the server

- **Date:** 2026-12-28
- **Task:** K-1228
- **Changes:** decision 0820 (when a public menu asks for its names) and builds on decisions 0493 and 0993.

## Context

The owner found Track and Follow abrupt and slow. The check already flipped at once (decision 0493), but the button was marked disabled until the server answered. That dropped it to 60% opacity in one frame, brought it back in one frame when the answer came, and ignored every press in between. The answer also waited for a second read, the menu's. The fill changed in 120 ms on a curve that does most of its work in the first few frames, so it read as a jump. The first open of a menu took about half a second on the live site.

## Decision

1. **A press shows in the next frame and the button stays live.** It is never disabled or dimmed while a change is sent. Later presses are kept, sent one at a time, and the last one wins. A press that ends where the server already is sends nothing. A refusal puts back only its own change and says why.
2. **A double click is one press.** Its second click would open the menu of what the first turned on.
3. **The change is seen.** Fill and rim ease together over 200 ms; the old word fades out as the new one rises 4 px into the same cell. Each word keeps its own color, because text that changes color as the fill does is lost halfway. The button keeps its size. Reduced motion changes at once.
4. **The answer comes first.** Following returns as soon as it is saved. The menu, with the new alert, is read after.
5. **The menu is read ahead.** When a mouse rests on a button for 80 ms and its press would open a menu, the names are read then. They are still in no page's HTML and are drawn only in the open menu, as decision 0820 wants; only the moment of asking moves.
6. **Other state changes follow.** A form button dims only after 150 ms of waiting, and eases. "Follow all" says so from the press. The checks in a menu fade, an alert's rows grow in and fold away, and an unfollowed legislator folds out of the Following list.

## Consequence

- Following makes one more small request than before, after the change is saved.
- Resting on a button without pressing may read a menu nobody opens.
- A new control that changes state should be this button, or keep its presses the same way (`components/AlertRows.tsx` does).
