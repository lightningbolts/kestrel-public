# Kestrel legal review packet

Draft — not yet reviewed by counsel. Last updated 2026-11-26.

This packet is for the lawyer who reviews Kestrel's [terms of service](terms-of-service.md), [privacy policy](privacy-policy.md), and [data accuracy statement](data-accuracy.md) (task K-20). It is not legal advice; it describes what the code does as of `main` on 2026-11-26, and lists the questions we need answered. Anything marked **unverified** could not be confirmed from the repository. Blanks marked `[OWNER: ...]` need a fact from Click.

## What Kestrel is

Kestrel tracks bills in state legislatures and Congress. It is owned by Click Platforms LLC (`[OWNER: state of organization]`, `[OWNER: legal address]`) and runs at `kestrel.joinclick.co`.

- **Public site, free, no account:** bills, actions, versions and text, fiscal notes (Washington), roll call votes, hearings, legislators, executive orders (federal and Washington), maps, dashboards, a district finder, and links to official comment and testimony pages. Language-model summaries of public bill text appear on bill pages.
- **Workspaces, free (one seat) or paid:** shared lists, positions, notes, clients and client guests, followed legislators, alerts (in Kestrel, email, Slack), dashboards, scheduled reports (PDF, Word, CSV), amendment drafting, and an audit log. Paid plans, at the prices in spec section 11: Advocate $25 a month or $250 a year (1 seat), Team $100 a month or $1,000 a year (up to 10 seats), Firm $300 a month or $3,000 a year (up to 50 seats), and Enterprise by agreement, through Stripe, by card or invoice. The code marks these as test prices; Stripe holds the real ones. `[OWNER: confirm the prices set in Stripe.]`

**Customers:** lobby firms, advocacy groups, government-affairs teams, and campaigns (paid); residents, reporters, and advocates (public site). The first pilot is in Washington State. No customer is under contract yet. `[OWNER: confirm.]`

## Data flows

| Data | Source | Where stored | Processor | Retention | Code pointer |
| --- | --- | --- | --- | --- | --- |
| Visitor IP address | Every request | Not stored by Kestrel code | Cloudflare (Workers, rate limiter) | Cloudflare's own logs: **unverified** | `apps/web/middleware.ts`, `apps/web/lib/ratelimit.ts` |
| Visitor IP and browser details | Browser loads fonts | Not stored by Kestrel | Google Fonts (browser contacts Google directly) | Google's | `apps/web/app/layout.tsx` (`FONTS`) |
| Typed address (as you type, 4+ characters) | Visitor | Not stored; Photon's answer cached 1 day under a SHA-256 key | Photon (komoot), from our server, line in the URL query | 1 day (answer only) | `apps/web/lib/address-suggest.ts`, `apps/web/app/api/address-suggestions/` |
| Submitted address | Visitor | Not stored or logged | Census Geocoder, from our server, line in the URL query | None | `apps/web/lib/geocoder.ts`, `apps/web/lib/actions/finder.ts` |
| Submitted address the Census finds nothing for | Visitor | Not stored; answers cached 1 day | Nominatim (OpenStreetMap Foundation) and Photon, from our server | 1 day (answers only) | `apps/web/lib/address-suggest.ts`; decision 0133 |
| Device location or dropped map pin | Visitor (browser prompt) | Not stored | None (our own PostGIS check) | None | `apps/web/lib/actions/finder.ts`, `apps/web/lib/actions/mapLocate.ts` |
| District codes | Lookup result | `kestrel_districts` cookie (httpOnly) | None | 1 year | `apps/web/lib/data/districts.ts` |
| Account: Click account ID, email, name | Click's account service (Supabase Auth: Google, Apple, email and password) | `app.users` | Supabase (Click's project) for sign-in; Supabase (Kestrel's database, us-east-2) | While the account is open | `apps/web/lib/supabase.ts`, `apps/web/lib/auth.ts`; decision 0028 |
| Session | Click's account service | `sb-…-auth-token` cookie on `.joinclick.co`, shared with Click's app, readable by page scripts; during Google and Apple sign-in also `sb-…-auth-token-code-verifier` (PKCE), until sign-in finishes | Supabase Auth | Up to 400 days (library default) | `apps/web/lib/supabase.ts`, `apps/web/middleware.ts` |
| Workspace content: lists, positions, notes, clients, follows, drafts, reports, alert rules | Customers | `app` schema, row-level security by workspace | Supabase; Azure worker reads it for alerts and reports | While the workspace is open; backups 30 days | `packages/schema/schema.sql` section 15 |
| "Last looked" times per user | User activity | `app.seen_marks` | Supabase | No limit set | `packages/schema/schema.sql` |
| Invitations | Admin | `app.invitations` (token hash only); the email also goes into `app.audit_log` on send and on revoke | Resend sends the email | Link expires after 14 days; row kept until revoked (expired rows are never deleted); audit log entry kept | `apps/web/lib/data/members.ts` |
| Domain joining | Admin's verified email domain | `app.workspace_domains` | Click's account service verifies the email | Until turned off | `apps/web/lib/data/domains.ts`; decision 0129 |
| Alert deliveries (bell, email, Slack) | Matcher | `app.deliveries` | Resend (email), Slack (webhook) | No limit set | `services/ingest/src/kestrel_ingest/alerts/` |
| Slack webhook URL | Admin | `app.slack_connections`, encrypted | Slack | Until disconnected | `services/ingest/src/kestrel_ingest/notify/slack.py` |
| Audit log | Every change | `app.audit_log`, insert only | Supabase | No limit set; never edited | `packages/schema/schema.sql` |
| Bill comparison requests (user ID) | Signed-in user | `ingest.jobs` payload | Supabase | No limit set | `apps/web/lib/data/compare.ts` |
| Billing: Stripe IDs, plan, status, seats | Stripe webhook | `app.billing`, `app.stripe_events` | Stripe (gets owner email, workspace ID, invoice company name) | No limit set | `apps/web/lib/billing/` |
| Rendered reports | Worker | R2 `kestrel-reports` | Cloudflare R2 | No limit set | `services/ingest/src/kestrel_ingest/reports/` |
| Nightly backup of `app` | Worker | R2 `kestrel-backups` | Cloudflare R2 | 30 days | `services/ingest/src/kestrel_ingest/backup/job.py` |
| Public bill text and summaries | Legislatures | `core` schema, R2 raw copies | Google Gemini API (bill text and summaries only) | Kept | `services/ingest/src/kestrel_ingest/text/summarize.py`, `detail.py`, `compare.py` |
| Public records naming people (legislators, governors, OFM fiscal note PDFs) | Official sources | `core` schema, R2 raw copies | Our own servers | Kept | `services/ingest/src/kestrel_ingest/` |
| Testimony (not live) | Planned records requests to the House and Senate, not sent yet, asking for counts only | Will be `core.testimony` (orgs) and `core.testimony_counts` (individuals as counts) | None yet | n/a | decision 0113 |
| Theme choice, Back link trail | Visitor | Browser storage only (`kestrel-theme`, `kestrel:trail`) | None | Until cleared / tab closed | `apps/web/components/ThemeToggle.tsx`, `BackLink.tsx` |

Our servers: the web app runs on Cloudflare Workers; background jobs run on a Microsoft Azure virtual machine (region **unverified**) and on a second server we run, which reads public data and runs builds and deploys. That second server is a processing location for personal data, not only public data. It holds the worker env file (decision 0079), which includes the migration owner's database URL, the backup database URL, the `kestrel_ingest` role's URL (that role bypasses row-level security and reads `app.users`, `app.memberships`, and other `app` tables), and the Resend and Slack keys. CI jobs run there too (decision 0089). Its credentials allow full database access, so it can reach account emails, workspace content, and encrypted Slack webhook URLs.

## Changes since the 2026-11-20 drafts

- **Sign-in moved from Clerk to Click accounts** (Supabase Auth; Google, Apple, email and password). The session cookie is shared with `joinclick.co`. Clerk is gone from every document.
- **Address suggestions and an OpenStreetMap fallback** (Photon as you type; Nominatim and Photon when the Census finds nothing). New processors and a new cookie-free cache.
- **Correction:** the old privacy policy said the address never travels in a web address. That holds from the browser to our server only. Our server sends it to the Census Geocoder (and now Photon and Nominatim) in the request URL.
- **Correction:** Google Fonts, loaded by every page, gives Google each visitor's IP address. The old draft did not mention it.
- **Correction:** PAC contributions were described as live; nothing loads them yet.
- **Joining a workspace by verified email domain** (Team and Firm).
- **Alert bell (in-app alerts)**, list and bill alerts, follow alerts, a personal workspace made on first Track or Follow, and "new since you last looked" times.
- **Held alerts** for votes whose counts do not add up are now built; the data accuracy statement no longer carries the owner note.
- **Bill comparisons and detailed summaries** by language model; a 5-a-day limit per user, with the requester's ID stored.
- **Washington fiscal notes** from OFM, **Washington cutoff dates** read from the Legislature's calendars, **executive orders** (federal and Washington), **census population estimates**, vote data from five legislatures' own sites, **OCR** for scanned bills.
- **Committee sign-in data** will come from public records requests that ask for counts only, not from a crawl (decision 0113).
- **Legislature-issued free API keys** are allowed for some states (decision 0045); the data accuracy statement no longer says no source needs a key.
- The domain is now known: `kestrel.joinclick.co`. A customer contact address is not: only `bot@kestrel.joinclick.co` receives mail today.

## Questions for the lawyer

**Testimony and RCW 42.56.070**

- Does the testimony feature comply with RCW 42.56.070(8)? Kestrel will store organizations by name, with position and a count of people who signed in for each, and individuals only as counts. No table holds an individual's name (AGENTS.md rule 11).
- Can a per-organization count of 1 identify a person, and should small counts be hidden?
- Our planned records requests (decision 0113, not sent yet) will ask the House and Senate to leave individuals' names out, so no raw file should hold them. Is the request text adequate before we send it? Must a commercial requester state its purpose? If a chamber can only send files with names, may we receive and strip them, given that rule 3 keeps a raw copy of every file?
- Do records obtained by request carry extra limits on commercial use or redistribution?
- Does showing registered lobbyist names (from the PDC, planned) in a paid product raise the same question?

**Company and contract**

- Click Platforms LLC's legal address and state of organization (owner to supply).
- Governing law; venue, arbitration or courts, and any class action waiver.
- Minimum age for an account.
- Notice period for price changes, and automatic renewal disclosures.
- Refund policy (refunds are made by hand in Stripe today).
- Who collects and remits sales tax, and whether prices include it.
- Whether a pilot's written agreement overrides these terms.
- Whether to limit bulk copying of Kestrel's compiled public data.
- Whether to make any uptime or freshness commitment for paid plans, or none.
- Whether a pro-rated refund is owed when a paid feature is removed.
- Notice period if Kestrel shuts down.
- Warranty disclaimer wording.
- Limitation of liability: the cap and excluded damages, with missed, late, or held alerts, wrong dates or votes, wrong language-model summaries or comparisons, and wrong generated amendment language in mind.
- Indemnity, in either direction.
- Notice period for changed terms, and how acceptance works.
- **New:** Kestrel accounts are Click accounts. Do Click's own account terms and privacy policy need to be linked or reconciled with Kestrel's, and which entity is the contracting party for sign-in?
- **New:** Domain joining lets anyone with a verified email at an admin's domain join as a viewer. Is the admin's checkbox enough consent on the organization's behalf, and should the terms say more?

**Privacy**

- Which privacy laws apply, and what rights, notices, and response deadlines they require.
- Legal bases for processing, if any applicable law needs them.
- Whether Click is a controller or a processor of workspace content, and whether Kestrel must offer customers a data processing agreement.
- Whether Kestrel needs data processing agreements with Cloudflare, Supabase, Microsoft Azure, Stripe, Resend, Slack, and Google.
- The Gemini API terms Kestrel uses. Only public bill text and summaries are sent, but confirm the paid-tier terms.
- **New:** Address search sends what a visitor types, keystroke by keystroke after 4 characters, to Photon (run by komoot), and failed lookups to Nominatim (run by the OpenStreetMap Foundation). Where their servers are is **unverified**. Both are free services with usage policies, not contracts, and the text is in the request URL, so their logs may hold it. Is the privacy policy's notice enough, do we need an opt-out, and does sending to services that may be outside the United States raise transfer questions?
- **New:** Google Fonts gives Google each visitor's IP address. Is notice enough, or should the fonts be served from our own host?
- **New:** The session cookie is shared across `joinclick.co` and its subdomains, so Click's other app receives it. Does that need its own notice or consent?
- **New:** We keep a robots.txt exception for Photon and Nominatim (and Washington's web services), on the ground that their own API terms allow the use. Any risk in that position?
- How to reconcile deletion requests with the append-only audit log, which names the person behind each change.
- Retention limits for alert delivery records, "last looked" times, comparison requests, the audit log, and rendered reports. None is set today.
- Wording for legal requests and business transfers.
- Breach notice commitments.
- Age threshold and wording for children.
- Wording for visitors outside the United States.

**Data accuracy**

- Whether the "no warranty" section of the data accuracy statement matches the disclaimer and limit of liability in the terms.
- **New:** Residents per district are Census estimates, fiscal amounts are read by machine from PDFs, and scanned bills are read by OCR. Is the statement's wording enough for each?

## Unverified

- Cloudflare log settings and retention (the Worker config turns on no log storage; the dashboard was not checked).
- Azure region; whether Supabase Auth (Click's project) and Resend keep data only in the United States.
- Where the second processing server is located.
- Whether the Gemini API key is on a paid billing account.
- What Click's account service collects about devices and sessions, and whether Click has its own privacy policy and terms to link.
- That Google Fonts sets no cookies (Google says so; not tested).
- Pilot customers and contracts.
