# 0432 An Alabama roll call that counts a member it does not list

## Context

The completeness audit of 2026-12-01 found 324 Alabama House floor roll calls of the 2026
Regular Session with `counts_match = false`, each one aye short. The Senate had none. The
adapter (K-120, decision 0236) stores one cast per member ALISON's `rollCallVotes` lists, and
checks the list against the reported `yeas`, `nays`, `abstains` and `passes`.

Three House roll calls were recorded on 2026-12-01 (K-361, `tests/fixtures/al_alison_k361/`):

- Roll 100 reports 70, 0, 31 and 3 (104 members) and lists 104. It adds up. Kristin Nelson is
  not listed.
- Roll 300 reports 96, 0, 6 and 3 (105 members) and lists 104: 95 Y, 6 A and 3 P. The tally
  counts Kristin Nelson, and the list leaves her out.
- Roll 600 reports 105 members and lists 105, Kristin Nelson among them.

So the parser drops no one. ALISON's own list leaves out a member its tally counts, for a stretch
of the session after she was seated. The response says nothing more: no member id and no seat. A
cast cannot come from the tally alone, since a cast needs a member. ALISON's GraphQL API refuses
introspection, and the site asks for nothing else on a roll call.

Decision 0025 holds a vote's alert while `counts_match` is false and releases it when a fetch
makes the casts add up. Decisions 0333 and 0410 say a catch-up over stored votes must never
release an old alert. Rule 3 says a fix reparses stored payloads, not the site.

## Decision

1. **The rule** (`al_alison.parse.fill_unlisted`). A roll call gets one more cast, for a named
   member, only when the roll call itself and the session's later roll calls prove it:
   - the listed casts are short of the reported counts by exactly one, in one position, and no
     position has more casts than it reported;
   - no name is listed twice; and
   - exactly one member listed on a later roll call of the same chamber and session (a higher
     roll call number) is not on this one.

   The cast takes that member's name as the later rolls print it, and the short position. Any
   other short roll call stays as printed and stays flagged. An earlier listing proves nothing,
   because a member who left before the vote is listed only earlier. Two candidates prove
   nothing either, for example when a seat that was empty at the vote was filled later.
2. **Live.** When the writer (`live.Runner.commit_roll_call`) reads a roll call that does not
   add up, it takes the proof from the roll calls core already holds for that chamber and
   session whose casts add up (`recount.last_listed`). During a session the later roll calls do
   not exist yet, so a new short roll call is still stored flagged. The recount fills it later.
3. **Stored roll calls** (`python -m kestrel_ingest.adapters.al_alison.live --recount <ALISON
   session> [--dry-run]`). For each of the session's stored roll calls that does not add up,
   the recount reads its stored `al-alison-votes` response from R2. It makes no request to
   ALISON. When the rule names the missing member and the stored casts are still the roll as
   printed, the recount adds that one cast. Then it links the cast by name
   (`cast_names.link_cast_names`) and counts the vote again (`commit.recount_votes`). It is an
   `al-alison` run of kind `backfill`, and it writes no events and no deliveries (rule 5). A
   vote already filled is left, so a second run changes nothing. `--dry-run` opens no run,
   writes nothing, and prints the counts it would reach.
4. **Held alerts.** A filled vote that announced a `vote.recorded` event keeps
   `counts_match = false`, so its held alert stays held for a person (decision 0025). This
   follows `commit.recount_votes` and decisions 0333 and 0410. Any other filled vote that now
   adds up takes `counts_match = true`. A roll call the live writer fills before writing it
   (point 2) is checked as written, as with any fresh copy.
5. **Where the write lives.** The recount adds the cast through a new
   `commit.add_cast_rows`, so `pipeline/commit.py` stays the one writer of bill tables
   (decision 0008). It does not use `commit_bill_votes`, because that skips a payload whose
   SHA-256 is already stored, and a rewrite through `write_votes` would release held alerts.
   The recount then uses `commit.recount_votes` and `cast_names.link_cast_names` as they are.

## Consequence

- Once the owner runs the recount for `2026RS`, the House roll calls in the stretch where
  ALISON's list left out Kristin Nelson store 105 casts that add up to their tallies. The ones
  that announced an alert still show in `holds list` and keep `counts_match = false` until a
  person checks them. The completeness audit's cast sums match for all of them.
- The filled cast's name comes from ALISON's own later listing, not from a stored seat table,
  so the rule does not depend on `core.person_roles` dates.
- A new session with the same gap stores its short roll calls flagged while it runs. A recount
  after later roll calls list the member fills them. The recount is not on cron.
