# 0876 Rule reminders have their own job and make up a missed day

- Date: 2026-12-23
- Task: K-981. Changes decision 0845.

## Context

The reminders "comments close in 1 day" and "takes effect" were recorded by the text worker, only on
their own day. The text worker shares two catch-up slots with backfills, and on most mornings waits
50 minutes and gives up. If those slots stayed busy for a day, that day's reminders were lost.

## Decision

- **Its own job.** Cron runs `python -m kestrel_ingest.follow_events` every 15 minutes in the live
  lane. It writes one `ingest.runs` row (`rule-reminders`), so a failure shows in ingestion health.
  The text worker no longer records reminders.
- **A missed day is made up for up to 3 days** (`LATE_DAYS`), when recorded, matched and sent:

  | Reminder | Its day | Recorded late |
  | --- | --- | --- |
  | Closes in 7 days | 7 days before | with 6, 5 or 4 days left |
  | Closes in 1 day | the day before | on the closing day, while comments are open |
  | Takes effect | that day | up to 3 days after |

- **The words count from the day the alert arrives:** "Comments close in 5 days", "Comments close
  today". The bell's are written when it is matched. An email's or Slack post's are counted again as
  it leaves, in the rule's own time zone, so a daily digest and a retry after midnight are right too.
  If comments close before the next daily digest, that reminder goes at once.
- **Checked again as a message leaves:** the limits above (a daily digest has one day more, but never
  after comments close), and that the date still stands: a deadline or effective date that moved, or
  a rule replaced or withdrawn, stops the message. A new date gets a reminder of its own.
- **Loading old filings stays silent.** A late reminder is recorded only for a filing first stored by
  the reminder's own day. One exception is kept from 0845: a filing stored with 6 days left still gets
  the first reminder, now with the right number.
- **No cursor.** The event key keeps each reminder to one, so the job needs no "last run" and
  cannot skip a day by saving one too early. Reminders already recorded are left out of the write.
- **One index**, `core.rule_filings (effective_on, jurisdiction_id)` for final and emergency rules.
  Closing dates already had one.

## Consequences

- After more than 3 days with no run, a rule's "takes effect" reminder is lost, on purpose: it is no
  longer news. The page still shows the date.
- The email provider's key for a closing reminder includes its words. If an attempt fails without a
  clear answer and its retry falls after midnight, the reader could get both messages.
- A deadline moved to a nearer day by its agency is reminded on the new date, as before.
