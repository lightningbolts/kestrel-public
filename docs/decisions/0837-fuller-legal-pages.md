# 0837 Fuller Privacy policy and Terms of service

## Context

The first public versions (decision 0707) were short, and the privacy policy left out data Kestrel stores: the bills a signed-in person opens, including on public pages, which the workspace's owners, admins, and editors can see (decision 0155); lobbying activity entries; notes on bill text; profile pictures; and the email suppression list. It also gave one AI daily limit, though limits now differ by plan. On 2026-12-21 the owner asked for much fuller documents, then asked that they make no new commitments, and on 2026-12-22 asked to apply them.

## Decision

- **Text.** `lib/legal-copy.ts` holds the owner's reviewed drafts, written by Claude. This is an exception to Neon writing site prose. Tables in the drafts are shown as lists, so the page frame does not change, and references to section numbers use section names.
- **No new commitments.** The text adds no notice period, refund right, response time, confidentiality promise, age limit, indemnity, venue, or arbitration clause. Promises already published stay.
- **Carried over.** The plan list, the saved chats text, the MCP token lifetimes, and the statements on what the AI usage log holds stay as they were, so no privacy statement becomes weaker.
- **Hosting.** Alerts, reports, and backups run on the Azure worker server. The server Kestrel manages itself handles public records only.
- **Notice.** Both earlier versions promise an email to account holders and workspace owners before a material change takes effect. On 2026-12-22 the owner decided that no email is needed for this change, because all five accounts belong to people who are part of Click Platforms. A later material change needs the email once anyone else has an account. The date in `LEGAL_EFFECTIVE` and `LEGAL_DATE_LINE` is the day this ships.

## Consequence

- A change to stored data, processors, cookies, retention, or plans must update `lib/legal-copy.ts` in the same pull request.
- No lawyer has reviewed the text. Venue and arbitration stay open.
