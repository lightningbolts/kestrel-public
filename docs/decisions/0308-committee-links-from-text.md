# 0308 Committee links from action text, for actions, committee votes and hearings

- Date: 2026-11-28
- Task: K-227. Builds on decision 0118 (action committees) and 0306 (one legislator matcher). Changes 0118's session rule.

## Context

On production on 2026-11-28, no Open States state had a single bill action linked to a committee. There were three reasons:

- Open States related entities are mostly empty.
- Decision 0118 linked a committee only if it had seats or a hearing in the bill's own session. Rosters exist only for the latest session (CA "20252026 Special Session 1", VA 2027, HI 2026, NY 2025-2026), so every earlier bill was blocked.
- No committee outside Washington has a short name, so codes such as "APPR" or "B. & P." matched nothing.

Committee votes on bills had no committee either: ca 13,616, il 7,124, hi 5,835, fl 5,282, md 2,486, oh 1,745 and co 1,024. Hearings that name a committee but give no key were also unlinked: md 3,130, al 487, and hundreds in ca.

## Decision

- **One reader.** `pipeline.committee_refs` reads the committee a line names:
  - **Referrals:** "REFERRED TO CODES", "Ref To Com On Rules and Operations of the Senate", "Assigned to s/c ...", "Remitido a Comisión de ...", and the last referral in the line.
  - **Reports:** "X: Favorable", "Reported from X".
  - **Matching a name to a committee**, tried in order:
    1. the short name
    2. `committee_key` with joining words dropped
    3. as an abbreviation, where each abbreviated word starts the committee's word ("B. & P.", "REV. & TAX.", "W., P., & W."), or a code of three to five capitals is one word with letters left out ("RLS", "APPR")
    4. the first of several committees ("JHA, FIN"; "REV. & TAX. and PUB. S.")
  - **Which committee wins:** the action's chamber is tried first, then joint committees. Within those, a committee that sat in the session comes before an active one, which comes before any other. If two committees are left, there is no link.
- **The session rule is a preference.** A committee that sat in the bill's session wins over one that did not. A bill of an earlier session falls back to the committee of that name on file. This replaces 0118's requirement of a seat in the session.
- **Reports.** A report that names no committee ("From committee: Do pass.", "Reptd Fav") takes the committee of the bill's last referral in the same chamber. "Do pass and re-refer to Com. on APPR." is linked to the committee reporting it, and its referral becomes the bill's last referral.
- **Committee votes.** A committee vote on a bill with no committee from the source takes the committee of the bill's last linked referral in the vote's chamber before the vote date. A referral on the vote's own day is left out, because that is the next committee.
- **Hearings.** A hearing that names a committee and keys none links to the one committee the name fits. An unchanged fetch sets it in place if the committee arrived later.
- **At ingest time.** Every writer uses the reader in the transaction that writes the row:
  - `commit_snapshot` (the normalizer and every fast adapter), for actions and hearings
  - `write_vote`, for committee votes
  - the committees import, which relinks the state's stored rows after it writes committees
- **Catch-up.** `python -m kestrel_ingest.pipeline.committee_links [--dry-run] [all | <state> ... | us]` links the actions and committee votes already stored. It runs 500 bills or votes a statement, each committed, and sets only rows with no committee. It writes no events and leaves `changed_at` alone (rule 5). It is a one-off run, with no cron line.

## Consequence

- Referrals and reports link in every state whose text names its committees, including earlier sessions.
- A wrong link is possible when a code fits one committee by letters but means another. The single-fit rule and the chamber-first order keep this rare, and a source key always wins over text.
- Hawaii's codes ("WAM", "HHS", "JHA", "CPN") mostly do not resolve without an official code table, so they stay unlinked. That table is out of scope here.
- The committees import may now write action and vote links. It writes no events, so alerts never fire on them.
