# 0729 Ask Kestrel from the search bar

- Date: 2026-12-11
- Task: K-765
- Builds on: decisions 0526 (a control holds its place), 0718 (the assistant turn), 0727 (the
  capsule and its lazy drawer), and 0728 (saved chats)

## Context

K-737 put Ask Kestrel in one header capsule and loads its drawer only on the first click. The
search dialog (K-34, decision 0041) answers a bill number or a few words with grouped results. The
owner's plan 3c (2026-12-10) asks for one extra row under those results, "Ask Kestrel: <the typed
text>", so a question typed into search goes straight to the assistant without a second place to
type it. Search itself must keep its requests, order, and speed; typing must never call a model.

The dialog is intentionally not a place to choose a model or to sign in. The row therefore shows
for every reader, signed in or not, and with or without a model key. Choosing it opens the same
drawer the header opens; the drawer's own states (signed out, no model, daily limit) stay exactly
as decision 0727 left them, with the question in the input.

## Decision

### 1. One pure rule: is the text a question?

`lib/assistant/askable.ts` exports `isAskable(text)`. The text is askable when it is not a bill
number and either

- has a question word at the start (who, what, when, where, which, why, how, is, are, does, do,
  did, can, should, will, list, show, find, compare, count),
- contains a question mark, or
- has more than four words.

A bill number is always a search, even with punctuation: "HB 1000", "HB 1000?", "SB5001",
"ESSB 5001", "hb1000", and a bare number never show the row. The check reuses the site's own
`billKeys` from `lib/search.ts`, so Washington prefixes and the other legislatures' forms resolve
exactly as search resolves them. A single plain word and a two-word name are searches, not
questions. The rule is pure: no fetch, no model, no database.

### 2. One tiny event opens the same drawer

`lib/assistant/open.ts` exports `openAsk(question?)`, which dispatches
`window` `CustomEvent("kestrel:ask", { detail: { question } })`, and `onAsk(handler)`, which hears
it and returns its cleanup. It imports nothing, so it can sit in a route's first load.

`HeaderCapsule` adds one effect that calls `onAsk`, opens the drawer with the same first-open shell
and `import("./Drawer")` its own button uses, and passes `initialQuestion` to `Drawer`. Closing
still returns focus to the Ask button. `Drawer` takes `initialQuestion?: string`: on its first
mount it fills the input with the question and focuses it, in every state. It never sends on its
own: only the reader's Send runs a turn. The Ask row can be the only, and so the active, row while
results are still loading, so an Enter meant for search could otherwise spend a turn of the reader's
key; filling the input keeps searching free of any model call.

### 3. The row in the dialog

`components/SearchDialog.tsx` appends one `role="option"` button to the dialog's existing
listbox, after every result. It uses the results' own `.search-option` look (10 px corners, the
same padding, the same `--sunk` selected shade, the same glide) and the same arrow keys: Down from
the last result reaches it, Up returns, and Enter or a click closes the dialog and calls
`openAsk(text)`. It has `tabIndex={-1}`, so the Tab order is unchanged. The row grows downward
after the results inside the listbox, so the field and the results above it never move while
someone types (the spirit of decision 0526). The label is
`ASK_HEADER_COPY.ask_row = "Ask Kestrel: {text}"`.

Choosing the row makes no request: it closes the dialog and dispatches the event. Typing still
makes only the existing `/api/search` request. The row shows before results arrive and whether the
reader is signed in or has a model, so it never disappears while the answer is being decided.

### 4. The bills page

On `/bills` with a `q` that `isAskable` accepts, one tiny client button,
`components/assistant/AskAboutButton.tsx`, sits above the results and above the empty state. It
says `ASK_HEADER_COPY.ask_about = "Ask Kestrel about this"` and calls `openAsk(q)`. A bill-number
search or an ordinary word search shows no button.

### 5. First load

The two new modules are tiny and are the only new static imports. The drawer, its view, the turn
client, the sandbox, and the K-743 history client stay in the lazy chunk; `SearchDialog`,
`HeaderCapsule`, and the bills page reach none of them. The measured growth is in
`docs/tasks/K-765.md`.

## Consequence

- A reader can type a question into search and press Enter, and the drawer opens with it already
  waiting in the input; one more Enter sends it.
- Search results, their order, their requests, and their speed are unchanged. No keystroke reaches
  a model, and choosing the row spends no key.
- A bill number, a single word, and a name remain searches; the row appears only for text that
  reads like a question or a request.
- The bills page offers the same one action for a question-shaped search, in its results and in
  its empty state.
- The drawer, its saved chats, and the sandbox add nothing to any route's first load. The
  first-load budget is the two small modules and the button.
- Left out, with reasons:
  - a model choice or a sign-in prompt in the search dialog: the drawer already owns those states;
  - a `/search` page: the dialog's "See all" still goes to `/bills?q=`;
  - sending the question before the row is chosen, or on a keystroke: typing must stay free.
