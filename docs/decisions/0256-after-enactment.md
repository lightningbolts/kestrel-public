# 0256 After enactment: dates and vetoes from the session law

- Date: 2026-11-26
- Task: K-68 (spec section 18, B7)

## Context

B7 asks for each enacted bill's effective dates by section, the sections that expire, the
sections the governor vetoed, and an alert on each effective or expiry date. The spec names the
enrolled text and veto messages "already in `core.bill_documents`". Washington publishes neither
as a separate document we store: the veto message is printed at the end of the session law PDF
(version key ending `.SL`), which the text worker already fetches as a bill version (K-12). The
session law also carries the code reviser's certificate of enrollment, which prints the act's
effective date already resolved (an emergency clause becomes the approval date; a vetoed
emergency clause leaves the general date), any section with its own date, and "(partial veto)".
`core.bills.effective_on` came only from the WSLWS status line, one date per bill.

## Decision

1. **Source: the Washington session law PDF**, read from the stored raw payload (rule 3), not
   fetched again. `text/enactment.py` parses it; `text/after_enactment.py` stores it. No new
   source (rule 1).
2. **What is parsed.** The certificate's `EFFECTIVE DATE` statement (the whole act less the
   sections it excepts, and each excepted section's own date); `This section expires ...`,
   `Section N of this act expires/takes effect ...`, and `This act expires ...` sentences; a
   null-and-void funding contingency, kept as kind `contingent` with no date; the starred
   headings and `*Sec. N was vetoed` notes; and the governor's message. A sentence inside a
   vetoed section is not law and gives no date. A date that does not parse is stored as null and
   shows "Not available" with the official link (rules for part B). Nothing is estimated.
3. **Tables.** `core.enactments` (one row per session law version), `core.enactment_dates`, and
   `core.vetoed_sections`, written only by the normalizer role (rule 2). The rows are replaced
   only when the SHA-256 of the parsed result changes (rule 4).
4. **Jobs.** `fetch_text` queues a `parse_enactment` job when it stores a session law PDF. The
   main text worker runs it. `python -m kestrel_ingest.text.after_enactment --queue-existing`
   queues the session laws fetched before K-68; the owner runs it after the migration.
5. **Alerts.** Two event types, `law.effective` and `law.expires`, recorded by each main text
   worker run (every 5 minutes on cron, so no new cron line) through `core.record_event()`
   (rule 26) on the date itself in the state's time zone. One event per bill, type, and date
   (dedupe key `enactment:<date>`), covering every section with that date. A date before the
   law's `first_parsed_at` is history and never alerts (rule 5), so loading old session laws
   writes no events. When both happen on one date (2689-S: section 4 takes effect and section 3
   expires on July 1, 2027), that is one event of each type.
6. **Tier.** B7 is an Advocate feature. The panel is on the workspace bill page, under the
   timeline, for paid plans; a Free plan workspace sees a line saying it starts on the Advocate
   plan. The two date alerts are bill alert choices, off by default, disabled on the Free plan
   and dropped by the server there, as email is (decision 0128). The public bill page does not
   show the panel.

## Consequence

- Only Washington is parsed. Another state's enacted bill shows no panel until an adapter for
  its session law format exists.
- `core.bills.effective_on` stays as WSLWS states it; the panel reads the session law.
- The panel's wording was written in the session, not by Neon (`agy` was not available on the
  archbox); it can be replaced word for word.
