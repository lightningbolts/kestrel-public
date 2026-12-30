# 0048 Public chamber charts and vote detail

## Context

Design spec section 5 asks for a vote page with every seat, how each party voted, who broke with their party, and the threshold and margin. Section 6 asks for the chamber's makeup on the legislators index and on a committee page. The workspace vote page (K-29) already drew most of this, but the public site showed only the result box. The spec does not say:

- what the hover bubble shows, where it goes, or what a click does;
- where party unity and tenure come from on a public page;
- which legislature the legislators index shows before a reader picks one;
- what a joint committee's page shows.

K-40 builds the public pages. Section numbers below are the design spec's.

## Decision

### The seat bubble

- Hovering or focusing a seat shows a bubble beside it: the member's name and "(D-12)" on the first line, then the position, "broke with party", and "chair" in sentence case when they apply ("Nay, broke with party").
- The bubble is absolutely positioned inside the chart box, so it never moves the page. It centers over the dot, sits above it when it fits and below when it does not, and slides along the edges so it never leaves the chart. The pointer stays over the dot, at least 10 px from the bubble's corners (`placeBubble` in `lib/seats.ts`).
- It uses the theme tokens (`--raised`, `--ink`, `--line-strong`), so it follows light and dark. It has `pointer-events: none` and `aria-hidden`. The aria-live caption still announces the seat's full label, and each seat keeps its `aria-label` and `<title>`, so the chart reads without the script.
- A click or Enter on a seat opens `/people/<id>`; Cmd-click or Ctrl-click opens it in a new tab. A seat with no known person has no link and the role `img`. The script uses a plain page load, not the side panel (0042), because the chart is also drawn outside the app router.
- Mouse-out falls back to the focused seat, so a keyboard reader does not lose the bubble when the pointer moves. Esc hides it.

### Party unity and tenure on public pages

- `core.party_unity` is a plain view that reads every roll call of the session. No table stores it per member (`ml.dashboard_figures` has it per party only). Rule 25 forbids running it when a public page opens, so public pages leave out:
  - the "Party unity" color mode (`PUBLIC_CHAMBER_MODES`);
  - the "Breaks this session" column in the broke-with-party table.
- The workspace vote and chamber pages keep both. When a per-member unity table exists, the public pages can add them back by reading it.
- Tenure comes from recorded roles, not `core.people.first_session_id`, which no loader sets (decision 0012). It is the whole years of unbroken service in the chamber, the same reading of `core.person_roles` as the directory's "in office since" (`SINCE_SQL` in `lib/data/people.ts`, which allows a gap of up to 7 days between terms):
  - on the makeup chart, from the start of the sitting member's run of service to today;
  - on a vote, from the start of the run that covers the vote's day to that day, so a historical vote shows tenure as it was then.
  - Each member is one lookup on the `person_roles` exclusion index (person, chamber, dates), read once per shared-cache entry, so the tenure mode stays on public pages. It also fixes the workspace views, which read the same query.

### Party breaks

- The vote seats query now finds a member's party majority by joining `core.vote_party_majorities` on the vote and the party at the vote, instead of reading `core.vote_cast_flags`. The rule is the same (a tie has no majority, and a member breaks only by voting against a majority). The join lets Postgres filter the grouped view to the one vote. A test checks every seat against `core.vote_cast_flags`.

### Public pages read the shared cache

- `loadVotePage` is keyed by the vote and the highlighted committee, and tagged with the vote's tag. `loadMakeup` is keyed by legislature, chamber, and committee. `loadCommittee` adds the chamber chart to its existing entry. The seat view, color, roll-call filter, and search only change what is drawn, so they are not in any key.
- A committee id from the query string is used only when it belongs to the chamber; any other is dropped.

### Legislators index

- "Makeup of the legislature" shows the legislature picked in the directory filter, or Washington (the v1 state) when none is picked, and its House unless Senate is picked. A one-house legislature shows its only chamber.
- Its controls are links and a GET form (`makeup`, `color`, `committee`), and the directory form carries them, so filtering the list keeps the chart. Switching House and Senate clears the committee, because committees belong to one chamber.
- Each legend row shows its count, and with a committee picked reads "5 of 58 Democrats".

### Committee page

- "Members in the chamber" shows the committee's chamber colored by party, this committee highlighted, and the chair ringed. A joint committee, or one with no member seated in the chamber's current session, shows no chart.

### Bill page

- Each roll call on a bill page links to "Chamber view" (`/votes/<id>#seats`). The spec asks for nothing more there.

### Forms and views without JavaScript

- "Highlight committee" keeps `MenuSelect` in both GET forms, the vote page's and the legislators index's. `MenuSelect` draws its options only on the client, and design spec section 2 rules out a native dropdown. So `components/CommitteeSelect.tsx` adds a `<noscript>` list of links beside it: None, then each committee. Each link keeps the page's other settings and marks the current choice with `aria-current`.
- Each vote page form carries the settings it does not edit as hidden inputs (`KeepInputs` in `components/VoteDetail.tsx`):
  - the committee form keeps the roll-call search and filter;
  - the search form keeps the view, color, and committee.
  - Defaults and empty values are left out, so the address stays short.
- Grouped by party squares are seats like the chamber view's: focusable, labeled, with the bubble, and a link to the member when the person is known.

### Roll call search and other votes

- The roll-call search matches the printed full name as well as the chart label ("A. Moreno"), every word in either, so "Anna Moreno" and "anna" both find her. The district still matches exactly.
- "Other votes on this bill" shows a roll call's official totals when it has no named casts, as the result box does (`reportedTally` in `lib/votes.ts`), not 0 to 0.

### Shared code

- The vote page sections live in `components/VoteDetail.tsx`. The workspace vote page still has its own copy, because K-39 (#59) was changing that file when this was built. Moving it to the shared components is a follow-up.

## Consequence

- Public readers get the full vote and chamber views with no per-request heavy query, but without party unity.
- A per-member unity table, written by a job, would let the public pages show unity. That is a separate task.
- The bubble's placement is a pure function with unit tests; its look in a browser is checked by hand.
