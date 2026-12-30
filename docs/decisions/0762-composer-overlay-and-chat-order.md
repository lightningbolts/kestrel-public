# 0762 The composer floats over the answers, and every chat row is in server order

## Context

On 2026-12-14 the owner compared Ask Kestrel with ChatGPT again:
- **Empty band:** answers stopped about 75 px above the composer. The band was the scroll padding, the footer's padding and the edit note's reserved line.
- **Picker:** the model picker was 44 px tall next to a 32 px Send button.
- **Alignment:** both controls stayed centered while a long question grew.
- **Chat order:** separately, a chat from Dec 12 sat at the top of Recents. The sidebar put any chat held in memory but missing from the list's first page above the server's rows, whatever its date. A chat opened from a link is such a chat.

## Decision

- **Footer overlap:** with a conversation open, the footer overlaps the scroller by 36 px, so answers scroll right up to the composer under the existing fade. Only the footer's own controls take clicks. The scroller keeps 48 px of bottom padding, so the fade never covers the last line.
- **Picker height:** it matches Send through `--ask-ctl`: 32 px, or 44 px at 900 px and below (decision 0447's touch size).
- **Alignment:** the composer aligns its items to the bottom. The controls get a margin that keeps a one-line question centered on them. A longer question grows upward, and the controls stay on its bottom line.
- **Chat order:** the sidebar sorts every row with the server's order, pinned first, then newest. A turn still running counts as newest.

## Consequence

The conversation reads as one surface down to the composer, and the controls never move while typing. Recents is always newest first, whatever chat is open.
