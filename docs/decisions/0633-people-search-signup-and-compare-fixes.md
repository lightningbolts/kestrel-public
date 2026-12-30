# 0633 People, search, sign-up, and compare fixes

## Context

The December 6 full UI/UX pass (`docs/reviews/2026-12-06-full-pass.md`) found the following on pages
about people, representatives, search, sign-up, compare, hearings, executive orders, and the
site frame:

- A former member's lede read "Democratic, ." and the heading carried "(Deceased)" from the source.
  The page also drew an empty photo box and a Follow button for someone who has left office.
- Source lines printed raw adapter ids ("openstates-people-retired", "ak-basis-hearings").
- `/people?status=former` kept the sitting-member makeup chart and printed zero sponsorship cells.
- `/reps` printed a district code ("House District 618") where New Hampshire stores a name
  ("Merrimack 18").
- `/reps` vote rows printed the clerk's journal text instead of the stored motion, result, and
  counts.
- Search ranked unrelated bills above an exact bill number, stemmed "housing" to "house", named no
  legislature on vote rows, and printed session slugs.
- `/sign-up` described a sign-in form under a "create account" heading.

## Decision

1. A profile's district clause appears only when the profile has a district. A trailing
   "(Deceased)" stays out of the heading and tab title, stays in the lede when the stored name or
   role says the member died, and hides the photo and Follow action for a former member.
2. Every adapter id the ingest code can write has a plain source name. A `-hearings` or
   `-hearings-backfill` run names its base source's hearing schedules.
3. The people directory hides the makeup chart for former members, prints a party word when the
   stored party has no color key, and leaves out a former member's empty sponsorship and committee
   cells.
4. A state district shows its stored name, shortened after the word "District", wherever a heading
   or representative card names it. A numeric name (Washington's "34") keeps the old words.
5. A vote grid row builds its label from the stored `motion_kind`, `result`, and cast counts:
   "Veto override on SB 661, Failed, 84 to 216". A vote without a bill or counts keeps the stored
   motion.
6. Search puts an exact bill number first, then the reader's state from the district cookie, then
   each legislature's current session. A query word ending in "ing" must also appear as written,
   so "housing" does not match "house". Bill rows name the session's display name and vote rows
   name their legislature.
7. `/sign-up` is a landing page for Click's sign-up, with the copy the audit specifies.
8. Compare stacks each bill as its own block on phones. When no bill has a summary or comparison,
   the page shows each bill's latest text under the sentence the audit specifies, and prints no
   empty source line.
9. Hearings filters fold below 900 px, and the page names the zone in plain words.
10. The footer's color segment reads "Device"; executive order facts are a ruled definition list;
    invitation and unsubscribe pages use the public frame.

## Consequence

The public pages match the design spec's rules for names, districts, and bands, and each finding
is covered by a test in `apps/web/test/k605-*`. Two parts were left for files this task does not
own: the address finder's reuse of an identical suggestion (`lib/data/districts.ts` and
`components/AddressCombobox.tsx`), and any hydration mismatch in the bill and committee pages.
