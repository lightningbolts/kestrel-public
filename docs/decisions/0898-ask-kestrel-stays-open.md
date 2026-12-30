# 0898 Ask Kestrel stays open while you use the page, and its sidebar moves smoothly

- Date: 2026-12-23
- Task: K-1027
- Builds on: decisions 0617, 0727, 0749, 0750, 0762

## Context

The owner (2026-12-23): "The new chat/search chat needs smooth hover glides like the rest. Also
clicking search chats should be smooth, not abrupt (smooth and seamless animation). The assistant in
general should also be able to be present without closing it, especially if someone is on a specific
page and wants to ask info about that page without opening/closing the assistant each time."

Decision 0749 made Ask Kestrel a `showModal()` dialog with a scrim, a focus trap and a scroll lock,
so reading the page meant closing it. Only the chat rows had the sliding shade (decision 0617's
pattern); New chat and Search chats had their own hover fill, and Search chats swapped itself for an
input at once, with a hard focus rim.

## Decision

- **One shade.** `ChatsList` hosts `useHoverGlide` on the whole sidebar (`.ask-chats`) for New chat,
  the closed Search chats row and every chat row. `useHoverGlide` takes an optional fourth argument,
  a scroller selector: a row inside it is shaded only where it shows, and the shade follows the
  scroller. Keyboard focus keeps its ring; the rows' own hover fills step aside while the shade shows.
- **Search chats becomes its field.** The icon is one element that never moves; the closed button's
  label and the open field's placeholder start at the same x and y. Opening fades in a separate rim
  (border and fill, 160 ms on `--ease`) and a clear button; closing fades them out, and a transition
  interrupted halfway reverses from where it is. The keyboard focus ring shows only when the field was
  opened from the keyboard. The search line and results take the list's place inside the scroller
  with a 160 ms fade, so nothing above them moves.
- **Docked above 768 px.** `useModal(onClose, modal)` opens the dialog with `show()` when `modal` is
  false and reopens it the other way when the width crosses 768 px. Docked, there is no scrim, scroll
  lock or trap; Escape inside it, Close, and the header button (now a toggle, `aria-expanded`) close
  it, and a click on the page does not. It renders at the end of the body, at z-index 25: above the
  page, under the sticky header (30) and so under the header's menus and the alert bell's panel.
  Modals, popovers and the search dialog are in the top layer, above it. Tab leaves it in reading
  order, as if it followed the Ask button: Tab from the button goes in, Tab from its last control goes
  on to what follows the button, and Shift-Tab reverses both.
- **It stays open.** `lib/assistant/client/dock.ts` keeps the open state, the chat on screen, its
  scroll and the sidebar in sessionStorage, tied to the tab by a token in `window.name`, because a tab
  opened from a link can start with a copy of the opener's sessionStorage. The public site and a
  workspace draw their own header, so the drawer unmounts between them: the next header opens it at
  once (the loaded chunk is kept in memory) with the same chat, draft, scroll and sidebar, and the
  saved-chats list is kept in memory too, so a navigation reads nothing again. A running answer lives
  in the root store already (K-848) and goes on. A restored dialog plays no motion and takes no focus.
- **It follows the page, and only a page the reader can see goes to a model.** The About line belongs
  to the dialog and the page on screen, not to a chat (a chat opened from the sidebar shows the current
  page). After each navigation the line is read from the page's markup (decision 0750); while the
  address has moved on but the heading is still the last page's (same element, words and subject id)
  no line is drawn, for up to four seconds. The line reads "About SB 5815", or "Now about Watch" once
  the page differs from the last question's, with Leave this page out.
  The rule, in `lib/assistant/client/pageContext.ts`: nothing from a workspace page (`/w`, `/account`,
  `/assistant`) reaches a model unless that page's About line is on screen when the question is sent.
  At the moment of the reader's action the page is read again, and the line's address and subject must
  match it, or the question goes without a page. A workspace page with no line sends nothing, not even
  its address, and a workspace address never carries its query. A public page with no subject still
  sends its address. Regenerate and an edited question take their context before they wait for the
  saved pair to drop; Regenerate keeps the question's own page if it was public or its line is on
  screen now, and otherwise sends no page. `launchTurn` never reads a chat's stored page. Each
  question keeps what it was sent with (`about` and `context` on the turn), and the conversation says
  "Asked about SB 5815" over a question whose page differs from the one before.
- **What a remount keeps.** Between the public and workspace headers the drawer remounts; it keeps the
  chat, draft, scroll, sidebar, the model the reader picked (an on-device choice never turns back into
  their key), and edit mode with its Esc draft. A dialog coming back (navigation, reload, the minimized
  bar) shows its own chat, never one whose answer finished meanwhile. A page's Ask or the search
  dialog's Ask while the dialog is open puts its question in the open dialog, in a new chat when asked.
- **Beside the page, not over it** (review, 2026-12-23). Docked, the dialog opens about 400 px wide
  with its sidebar closed, against the window's right edge 16 px in, under the header, the full
  height below it; the same on public and workspace pages and on a page with no subject, so it never
  changes size between pages. Widening by the handles and the full view stay, and a size the reader
  chose is kept for next time (`kestrel.assistant.dock-size`, apart from the 768 px dialog's size).
- **Narrow.** The resize floor is 360 px wide (was 560 px). Under 600 px, measured on the width the
  dialog is drawn at (the side panel can cap it), the sidebar closes and opens over the conversation,
  as on a phone, and a choice in it closes it. The control that moves the
  dialog to another edge is left out: the anchor, resize handles and grow motion all assume the
  top-right corner, so it is not simple.
- **The side panel.** Where both fit (888 px and wider: 480 + 360 + gaps), the docked dialog moves
  left of the bill side panel with a `translate`, narrows to the room left and rises above the panel's
  scrim (z-index 41), so neither covers the other's controls. There the panel is not modal: no
  `aria-modal`, it does not pull focus out of the dialog, and Tab goes round the dialog's controls and
  the panel's. Narrower, the panel is the true modal it was, over the dialog.
- **768 px and below** keep the modal sheet (and the 768 px anchored dialog) with a Minimize button.
  The chat then waits in a small round bar at the bottom right that opens it again; the body reserves
  76 px after the footer while the bar shows, so the bar never covers the footer, and toasts rise
  above it. After a reload at this width the bar comes back instead of the sheet.
- No request is added: the page context is read from the page, and a closed dialog loads nothing.

## Consequence

- Four older assertions described the modal at every width, the 560 px floor and the old chip words;
  they are updated in their own commits.
- First load grows by the dock helper (under 1 kB); the drawer, its copy and the chat list stay lazy.
