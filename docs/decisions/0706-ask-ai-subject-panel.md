# 0706 The Ask AI panel on people, committees, and roll calls

## Context

K-725 (decision 0702) made an answer about a subject (`person`, `committee`, `vote`, and the
kinds after them), and K-726 built the facts for each public kind. The panel itself was still a bill
panel: its tasks, addresses, and answer rules were the bill's, and `AskAiSection` was mounted only on
the bill, bill-text, and workspace bill pages. The design spec covers the bill panel but not where
it sits on another page, how a subject's facts link back to their pages, or what a saved answer says
when the records behind it have moved.

The owner-approved plan (K-727 row) mounts the panel on any public subject and keeps every bill
guarantee. The bill presets, `PRESET_VERSION`, prompt text, cache keys, and markup must not change.

## Decision

**One section, a subject prop.** `AskAiSection` accepts a `subject`. The three bill mounts pass
`{kind: 'bill_version', version, compare, textSource, votesHref}` and the section renders the same
markup it did before; a snapshot recorded from main proves it. The panel reads a bill exactly as
before (the same `?ai=` value, `outputs`/`generate`/`input`/`private` requests, Vote outlook facts,
progress lines, warm on-device session, timeout, and retry). A subject passes
`{kind, id, asOf, ws?}` and the panel uses the subject registry for its tasks and per-task formats
and `subject=<kind>:<id>` for its addresses.

**Two chunks, one look.** A subject is not a bill with different words: it reads a facts block
instead of bill text. Its panel is therefore its own lazy chunk, `AskAiSubjectPanel.tsx`, which
`AskAiPanel` loads through a second dynamic import only when a page passes a subject. The bill panel
keeps its own chunk, so the subject registry, its prompts, `sha256Hex`, its copy, and its on-device
runner never reach a bill page. The subject panel draws its own `SubjectPanelView` and
`SubjectAnswer`; the bill's `PanelView`, `Answer`, `copy`, `state`, and `onDevice` are unchanged, so a
bill's behaviour and chunk stay as they were. The subject's on-device runner repeats the bill's
session, streaming, timing, and private store in its own module, so neither bill worth of code is
pulled into the other's chunk.

**Mounts.** `AskAiSection` mounts on `/people/[id]`, `/committees/[id]`, `/votes/[id]`, and
`/w/[ws]/votes/[id]`. It renders **inside the page's existing summary or overview band, below that
band's content**, not as a new band: on people and committees it sits after the overview columns in
the first band, and on a vote page after the Result panel in the result section. No existing band
changes colour on any of the four pages (decision 0636). The page passes the newest as-of time that
is also a fact input; the panel reads nothing on the server for AI (rule 25). The workspace vote page
is the public vote subject, not a workspace subject.

**Facts with links are saved with the answer.** `app.ai_outputs.facts` is nullable jsonb holding
`[{text, href}]`, the facts exactly as the model saw them. A generate miss writes its builder's
facts; an on-device answer sends back the facts `/api/ai/input` gave the browser, validated (at most
200 items, 400 characters per text, same-site paths starting with `/`). The existing
`/api/ai/outputs` read returns them in `SubjectOutputView.facts`. The list shows as "Written from
these facts" under the answer, each line linked to its page, and a long list folds behind `<details>`.
There is no facts route: a page render never runs a builder, and the stored answer cannot pair a line
with a fact that changed after it was written. Bill answers keep `facts` null.

**Stale facts.** `SubjectOutputView.factsAsOf` is the facts' as-of time. When the mounted page's
as-of is newer, the panel shows one line, "Written from data as of <local time>. The data has
changed since.", with Run again. The page's as-of uses only values the page shows and the builder
reads: a person's profile time; a committee's own time plus its hearings in the builder's windows.
The time Kestrel last read the legislature and the scores' trained time are not fact inputs and stay
out of both, so an ingest run cannot make every answer look stale.

**Account usage.** `/account/ai`'s usage table gains a Subject column. A row's kind is its stored
`subject_kind`, else its task's kind, read with its `subject_id` through `output_id`'s primary key.
A person, committee, or roll call links to `/people/<id>`, `/committees/<id>`, or `/votes/<id>`; other
kinds show plain words. The column never links to a filtered usage list; the keyset pager is
unchanged and still holds its place (decision 0526).

**Copy.** The subject intro, task help, source line, facts heading, show-all line, stale line, Run
again, kind labels, `"Bill version"`, and the usage Subject head are short placeholders marked
`// COPY: Neon`; Neon writes the final words later.

## Consequence

- The bill panel's first load, markup, requests, prompts, cache keys, and chunk are unchanged within
  a few hundred bytes; the subject panel is a second lazy chunk loaded only when a page asks for it.
- A subject panel's saved answer shows the records it used, each linked to its Kestrel page, and says
  when the page has newer data than the answer did. Showing it reads one saved answer and nothing
  else.
- A public page still reads nothing for AI when it renders, and its first-load script grows only by
  the tiny mount stub that draws the reserve.
- `/api/ai/facts` is gone, so there is one fewer public route and no page-view facts builder.
