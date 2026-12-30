# 0222 Bills open the full page in one click

## Context

Decision 0042 made a plain click on a bill number, a bill title, or a bill table row open the bill in the side panel. Reaching the full page then took a second click on "Open full page". After reviewing the live site (2026-11-26), the owner asked for a way to go straight to a bill's full page: "currently anyone who wants to view a bill in more detail has to double click or click twice in order to view the actual full page." K-164 asks for one click to the full page by default, with the preview kept as an opt-in.

## Decision

- **Default.** A plain click on a link to a public bill page (`/bills/<state>/<session>/<id>`) or a workspace bill page (`/w/<ws>/bills/<id>`) navigates to that page. A plain click on a `data-panel-row` bill row follows the row's bill link. The page-loading bar shows as for any navigation.
- **Opt-in preview.** A reader can choose "Open bills in: Preview". Then bill links and rows open the side panel exactly as decision 0042 describes. People and committees open in the side panel either way, because the owner's request was about bills.
- **Where the choice lives.**
  - A cookie, `kestrel-bill-open` (`page` or `panel`, one year, `SameSite=Lax`, readable by scripts), holds it for every reader, signed in or not. Only the click handler in the browser reads it, at click time, so no page render depends on it and decision 0035's shared reads stay cookie-free.
  - For a signed-in reader, the choice is also saved on `app.users.bill_open` (`text`, `CHECK` in `page`, `panel`, default `page`; Drizzle migration 0016). A column on the user's own row needs no new table and no new policy: `users_read` and `users_self` already limit a user to their own row. The switch calls `saveBillOpenAction`, which takes the user id from the session and does nothing when signed out. The workspace layout reads the saved value and copies it into the cookie when they differ, so the choice follows the reader to another browser once they open the workspace.
- **Controls.** The switch is a segmented control, "Open bills in: Full page / Preview", in the site footer beside the color scheme switch, so it is on every public and workspace page. The side panel's "Open full page" becomes a button, and a bill panel adds "Always open bills as a full page", which opens the page and sets the choice back to Full page.
- **Modified clicks.** Cmd-click, Ctrl-click, Shift-click, Alt-click, and middle-click are unchanged: the browser opens the full page in a new tab or window, on links and on rows alike.
- **Keyboard.** Enter on a row that J and K focused clicks the row's link, so it follows the same choice. Cmd-Enter or Ctrl-Enter is the browser's new-tab click. The shortcuts dialog says what Enter does with the reader's choice and lists Cmd-Enter.

## Consequence

- A copied `?panel=` link still opens the panel for anyone, whatever their choice; the choice only changes what a click does.
- A signed-in reader who changes the switch on the public site keeps the new value on their account; a failed save leaves the cookie set in that browser only, and the next workspace visit restores the saved value.
- The choice is per browser until the reader signs in and opens the workspace. A shared computer keeps the last reader's choice, the same as the color scheme.
