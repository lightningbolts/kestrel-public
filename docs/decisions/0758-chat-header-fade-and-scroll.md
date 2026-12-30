# 0758 Chat title, scroll edges and answer controls

## Context

The full assistant page hid the chat title. Readers had to find the same chat in the sidebar to manage it, and a long answer ended abruptly above the composer. A reader checking Washington HB 2655 also received another summary when they asked to see the text.

## Decision

The page and dialog share one title menu with the sidebar's popover, keyboard navigation, rename and pin handlers, and six-second deferred delete. Download as Markdown stays local. With the sidebar closed, show Undo above the composer. A new conversation says “New chat”. The existing messages read returns the title and pin from its user-scoped visibility query so a deep link works beyond the first sidebar page.

The transparent 40 px bottom mask and the 24 px top mask after scrolling are functional scroll fades that reveal the underlying surface, not decorative gradients. Use the raised surface and menu shadow for the composer. Follow streaming only within 24 px of the bottom. Beyond 200 px, offer a centered arrow outside the scrolling content. Its opacity changes over 160 ms on the site curve. Reduced motion removes the transition and uses instant scrolling.

Keep the header and action targets in place. Reserve room for the model, time and collapsed Sources. Append proposed actions after the turn controls so their arrival leaves those controls in place. Use the same bounded column and Markdown renderer throughout the turn. Detect numeric columns only in assistant tables. A late thread read may populate the cache but only the latest selection changes the visible chat.

Both model paths use version 5 of the shared rules. A question about what a bill says requires a fresh text read, paging as needed and a quotation or citation to the relevant sections.

## Consequence

The two views use one pending delete and one Undo timer. The existing authenticated route returns three extra thread fields without another query. No share link or new endpoint is needed. The hard harness gains three turns and checks for a successful text read and a section reference on the final follow-up.
