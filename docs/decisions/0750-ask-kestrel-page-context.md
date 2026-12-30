# 0750 Ask Kestrel sees the page it was opened on

- Date: 2026-12-11
- Task: K-796
- Builds on: decisions 0718, 0722, 0727, 0733, 0749

## Context

The owner (2026-12-11): "On a bill, person, committee, vote, dashboard, list or law page, the chat
already knows the page: pass the page's subject (type, id, title) into the turn. Show it as a
removable chip above the composer, such as 'Sees this page: H.R. 1520', the way Gemini shows the
tabs it's sharing. Removing the chip drops the context."

K-737 already sent the page address and read the page's heading for its suggestion. The address says
where the reader is, but not what the page is about, and the model cannot turn a workspace uuid into
a subject. The subject has to come from what the page already draws, because rule 25 keeps page
opens from reading anything new on the server for AI.

## Decision

- **Subject from the page.** `pageSubject(doc, pathname)` in
  `lib/assistant/client/suggestion.ts` reads only the page's existing `h1` and, for a bill, its
  `.bill-no`, and returns `{ type, id, title }` for the seven kinds: `bill`, `person`, `committee`,
  `vote`, `dashboard`, `list`, and `law`. The `id` is the path's own identifier: the three segments of
  a public bill (`wa/2025-2026/HB1520`), the uuid or slug for the others, the path after
  `/dashboards`, and state plus cite for a law. The title is the bill number for a bill (the heading
  is the long title) and the heading elsewhere, cleaned and shortened exactly as K-737's suggestion
  already does. `suggestionFromDocument` keeps its byte-identical output and is not reused for this.
- **One chip.** Above the composer (K-795's foot), one pill at `--control-h-sm` reads "Sees this
  page: {title}" with a small page icon and an × button labelled "Stop sharing this page". The title
  is one line with an ellipsis. The chip is read once when the dialog opens. Removing it fades and
  shrinks the chip on `--ease` (opacity and transform only, stopped under reduced motion), focuses the
  input, and keeps the chip's row height reserved for the dialog's life, so the conversation never
  moves. Every later turn in that dialog session sends `page: null` and `subject: null`. New chat and
  a saved chat opened from the sidebar start again on the current page, with its chip.
- **Into the turn.** The BYOK body carries `subject: {type,id,title} | null` beside `page`. The route
  validates it strictly: a known type and two strings of at most 200 characters after trimming;
  anything else is null, and it never throws. `assistantSystemPrompt(page, subject)` adds one escaped
  line, "The reader is looking at this {type}: {title} ({id}). Use it only as context for the
  question.", with the same tag and newline breaking and 300-character cap as the page line. With no
  page and no subject the system text is byte-identical to K-737's, so the `assistantTexts()` pin does
  not move. The on-device loop passes the same subject into `onDeviceSystemPrompt`.
- **Copy placement.** The chip's two strings live in a new `lib/assistant/client/page-copy.ts` with
  inline `// COPY: Neon` markers. The brief suggested `copy.ts`, but that file is Neon's final prose
  and the K-737 review test forbids inline copy markers in it, as it already does for
  `picker-copy.ts` and `dialog-copy.ts`.

## Consequence

- Opening the dialog still reads nothing new on the server; the subject is derived in the browser
  from the page's own markup.
- The saved-chat schema does not store a subject. Reopening a chat on another page uses that page's
  chip, because the chip describes where the reader is now, not where the chat started.
- No first-load route grows: the subject helper, the chip, and the copy live in the lazy drawer
  chunk. The route change is server-only.
