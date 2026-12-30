# 0128 Alerts on lists and single bills

- Date: 2026-11-25
- Task: K-87 (finding F-36 of the 2026-11-25 user test)

## Context

"Your alerts" listed only followed legislators (decision 0046). Spec section 10 lets a rule cover
one bill, one or more watchlists, one client, a saved filter, or whole jurisdictions, and section
6 puts alert rules on the settings page. `app.alert_rules` and the dispatcher (`alerts/match.py`)
already handle the `bills` and `watchlists` scopes, but no screen wrote such a rule, so a member
had no way to be told about activity on the bills the workspace tracks. The spec does not say
which event types a member picks from, how a rule's rows are kept per channel, or what the Free
plan gets while its daily digest is not sent (decision 0018).

## Decision

1. **Personal rules, one row per channel.** A list alert is the user's own `app.alert_rules` row
   per channel with scope `{"watchlists": [<list id>]}`; a bill alert uses `{"bills": [<bill id>]}`.
   The rows follow decision 0046: a channel taken off keeps its row with no event types, turning
   the alert off pauses every row and keeps the choices, and every create or change is audited.
   Row-level security (`rules_own`) already limits each member to their own rules; the code also
   names the workspace (rule 16). No migration is needed.
2. **The event types are the Slack rule's, less any the normalizer does not emit.**
   `lib/billAlertKinds.ts` holds the list Slack rules already offered (stage, hearings, votes, text
   versions, every action, fiscal notes, enactment, veto) with the same defaults; `lib/data/slack.ts`
   now reads it from there. Amendment changes are left out because no pipeline emits
   `amendment.changed`, so such a rule would never fire. A test checks every offered type against
   the event types `services/ingest` emits. Fiscal notes stay because K-94 (#162) emits
   `fiscal_note.added`.
3. **Channels and cadence.** In Kestrel and by email, instant. In Kestrel is read from the alert
   bell (decision 0132), so it is offered again and is the default for a new alert. The Free plan
   has no email until the daily digest is sent (decision 0018), so on the Free plan the form offers
   In Kestrel only and shows the email choice disabled with its plan note; saving drops email
   there. (Before the bell, In Kestrel was left out because no screen read in-app deliveries.)
4. **Where they are set.** "Your alerts" gains Lists (every open list the member can read) and
   Bills (each tracked bill the member has an alert on). A bill the workspace stopped tracking
   stays listed while its alert is on, and on its bill page too, so the alert can be turned off.
   It cannot be turned back on until the bill is tracked again. "Your alerts" is in every member's
   folder tree, client guests included. A bill alert is set from the workspace
   bill page's aside, under "Your alert", only when the workspace tracks the bill. A client guest
   can set alerts only on the lists and bills row-level security lets them read, and the
   dispatcher keeps their deliveries to their client's items.

## Consequence

An Advocate, Team, or Firm workspace that moves to the Free plan keeps any email list or bill rule
already saved, and the sender still sends it: the dispatcher skips Free-plan email for follow
rules only. Closing that gap is a dispatcher change in `services/ingest` and is left for a
follow-up. Client and jurisdiction scopes are not offered yet.
