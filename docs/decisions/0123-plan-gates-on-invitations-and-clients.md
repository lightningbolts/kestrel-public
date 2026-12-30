# 0123 Plan gates on invitations and clients

- Date: 2026-11-25
- Task: K-87 (finding F-34 of the 2026-11-25 user test)

## Context

The user test found that a Free workspace's settings page offered invitations and clients
(F-34). Spec section 11 gives the Free and Advocate plans one seat, the Team plan up to 10, and
the Firm plan unlimited seats. It puts clients and client guest access in the Firm plan. Design spec
section 7 marks Clients as Firm-only. The code had no single place for these rules, so each
feature checked `ws.plan` itself.

## Decision

1. **Plan rules in one place.** `lib/billing/plans.ts` gains `SEAT_LIMITS` (spec section 11),
   `canInvite` (more than one seat), and `hasClients` (Firm). Nothing else is new: the values are
   the ones `PLAN_OFFERS` already states in words.
2. **Seats count open invitations.** On the Team plan, members plus open, unexpired invitations
   may not pass 10, so a batch of invitations cannot overfill the plan before anyone accepts.
   Client guests take a seat like anyone else. Only the Firm plan has them, and it has no limit.
3. **Checks run in the actions.** `checkInviteLimit` and `checkClientsAllowed` (in
   `lib/data/limits.ts`) run in the invite and add-client server actions. The seat count runs
   under an advisory lock, as the list limit does (decision 0040). `invite()` and `addClient()`
   stay unchecked so the superuser fixtures keep working.
   Resending an invitation runs the same checks (`checkResendLimit`). An expired invitation holds
   no seat, so resending one needs a free seat; an open one already holds its seat.
4. **Settings page.** On the Free or Advocate plan, the settings page shows a plan note in place
   of the invite form and the Add client form. The role menu offers Client guest only on the Firm
   plan.

## Consequence

A Free or Advocate workspace that already has pending invitations or clients keeps them. The
checks stop only new ones. Downgrading a Team workspace with more than 10 people removes no one,
but no invitation can go out until it is back under the limit.
