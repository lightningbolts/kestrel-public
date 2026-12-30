# 0959 A topic's plan starts from the codes, and party breaks come from the record

- **Task:** K-1180
- **Date:** 2026-12-26

## Context

Topic comparison (decision 0940) sent the reader's words alone to their own model for a plan. The two topics stored in production, "AI" and "ice cream", both failed with "state law does not cover this topic" on a small model. The stored codes have 121 headings on artificial intelligence in 28 jurisdictions, and 21 on ice cream in 13.

Asked who broke with their party on H.R. 1681, the assistant said the records give no party. Every cast on that vote has one. The bill's roll calls reached the model as names only, and in an answer that listed 384 names it made up districts.

## Decision

- The planning call sends the topic, what Kestrel already takes it to mean, and up to 40 matching section headings, at most 3 per legislature. The model may refuse only a named person or something that is no subject.
- If it still refuses while the codes have matching headings, it is asked once more. The second call is logged and counts toward the daily limit. With no matching heading the refusal stands.
- `LAW_VERSION` is `l2`, so plans stored before this are made again.
- A party's side is the position, Aye or Nay, that more of its members took. A tie has no side, and independents, nonpartisans and members with no stored party have none. This is the rule the vote pages already use.
- "Who broke with their party" on one bill or roll call is answered from the casts, not written by the model. A bill's roll calls also name each member who voted against their party's side, with the seat held at the vote.
- When an answer writes "Name (Party, District)" for a member of a roll call read in that turn, the seat is replaced with the one on record.

## Consequence

A refused topic with law behind it can cost the reader two short calls instead of one. A member with no stored party on a cast is never said to have broken with one.
