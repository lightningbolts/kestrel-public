# 0654. Every alert says exactly what changed, and when Kestrel saw it

## Context

The alert email described each event fully (alerts/message.py): "Hearing scheduled: Children and
Human Services, Dec 8, 2026, 9:30 AM EST, Room 121", "On the Resolution S.Res. 979, 51 Aye to 43
Nay". The bell and the workspace Activity view used a shorter table of labels instead ("Hearing
scheduled", "Vote recorded", "Sponsors changed", "New version of the text"), and the bell showed
only a date. Technical spec section 10 ("Message content") already asks every alert for the event in
plain words, the date the legislature acted, and the time we detected it. On 2026-12-07 the owner
asked that alerts make it easy to tell exactly what changed, and show the time.

## Decision

- `eventText` (lib/data/activity.ts) follows the email's `describe` for every event type: a stage
  move names the stage it left, a vote names its motion and Aye and Nay totals, a hearing names its
  committee, time, room, and any status other than scheduled, a sponsor change names the sponsor, a
  new version names its label, a fiscal note its status and amendment, and a session law date its
  day and sections. The bell and the Activity view both read it, so all three say the same thing.
- A hearing's time and the bell's time name the legislature's zone (`core.jurisdictions.timezone`),
  as every time on the site does (decision 0038).
- Each bell row ends with when Kestrel detected the change, with the time of day ("Detected Dec 7,
  2026, 3:42 PM EST"), after the legislature's own date when that was another day ("Action Dec 4,
  2026 · ..."). The time is in a `<time>` element. An entry cached by an older version, without the
  detection time, still shows its date. The two labels are Neon's.

## Consequence

A reader can tell from the bell alone what happened, when the legislature did it, and how fresh
the news is, without opening the bill. The email, bell, and Activity view cannot drift apart again
while they share the same rules; a new event type needs its words in both `describe` and
`eventText`.
