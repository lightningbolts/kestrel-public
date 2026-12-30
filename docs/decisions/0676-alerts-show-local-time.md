# 0676 Alerts and "changed since your last visit" show the reader's local time

## Context

Decision 0038 showed every time of day in the legislature's own zone. The alert bell therefore read
"Detected Dec 8, 2026, 2:44 PM EST" to a reader in Pacific time. The owner asked, on 2026-12-08, for
alerts to use the reader's local time wherever they are displayed to a person.

## Decision

The alert bell and the "Changed since your last visit" list on a workspace bill page draw each
detection time in the reader's own browser zone (`Intl.DateTimeFormat().resolvedOptions().timeZone`).
The server cannot know that zone, so it renders the legislature's zone first and the browser replaces
it on load. Dates the legislature acted on stay dates (rule 7). Other panels' "as of" lines keep the
legislature's zone under decision 0038 until the owner says otherwise.

## Consequence

Stored values do not change. The bell's text can differ between server and browser render, so those
`<time>` elements use `suppressHydrationWarning`. Emails and other server-only output still name the
legislature's zone.
