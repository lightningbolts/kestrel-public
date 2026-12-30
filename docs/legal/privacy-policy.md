# Kestrel Privacy Policy

Draft — not yet reviewed by counsel. Last updated 2026-11-26.

Click Platforms LLC ("Click", "we", "us") runs Kestrel at `kestrel.joinclick.co`. This policy says what personal data Kestrel collects, why, who else handles it, and what you can do about it. It describes how Kestrel actually works today. When that changes, we will update this policy.

[LAWYER: Click's legal address, and which privacy laws apply (for example, state consumer privacy laws and their thresholds). Add any rights or notices those laws require.]

## 1. The short version

- The public site works without an account. We do not run advertising or analytics trackers. Our pages load their fonts from Google Fonts, so Google sees your IP address when a page loads.
- If you look up your district, our server sends your address to the US Census Bureau to find it. As you type, and when the Census Bureau cannot find an address, our server also asks OpenStreetMap search services for matching addresses. We do not store or log the address. We keep only your district codes, in a cookie on your device.
- If you use a workspace, you sign in with a Click account. We store your name, email, and the content your team adds. Only members of that workspace can see it.
- We do not sell personal data. We do not send your workspace content or personal data to a language model. The language model sees only public bill text and summaries of it.
- Kestrel also shows public records about legislators, governors, and agencies. For hearing testimony, we will name organizations and only count individuals.

## 2. Visiting the public site

**What we collect**

- **Your IP address**, which reaches our host, Cloudflare, with every request. We use it to deliver pages and to apply a rate limit (120 requests a minute per IP address). Kestrel's own code does not write IP addresses to our database or logs. [OWNER: the Worker's configuration file turns on no log storage; confirm Workers Logs and the other Cloudflare log settings in the dashboard before launch, and state Cloudflare's log retention here.]
- **Your IP address and browser details, seen by Google Fonts.** Each page tells your browser to load its fonts from Google's font servers (`fonts.googleapis.com` and `fonts.gstatic.com`). Your browser contacts Google directly to get them, so Google receives your IP address and the usual browser request details. [OWNER: decide whether to serve the fonts from our own host instead, which would end this.]
- **Your street address, if you use the district finder or the map's address search.**
  - *As you type.* After 4 characters and a short pause, our server sends what you have typed to Photon, a free address search run by komoot on OpenStreetMap data, and shows up to 5 suggestions. Your browser never contacts Photon. Photon sees our server's address, not yours.
  - *When you submit.* Our server sends the address to the Census Bureau's Geocoder, a free government service, to get a map point and district codes. We then check the point against district maps in our own database. If the Census Bureau finds nothing, our server asks Nominatim (the OpenStreetMap Foundation's address search) once and Photon once, and shows you up to 5 "did you mean" choices.
  - *How it travels.* Your browser sends the address to our server in the body of a form request, never in a web address. Our server then sends it to the Census Bureau, Photon, or Nominatim as part of the request's web address, as those services require, so their own server logs may record it.
  - *What we keep.* We do not store the address in our database, log it, or put it in error messages. We keep Photon's and Nominatim's answers (the matching addresses they return) in Cloudflare's cache for one day, filed under a one-way fingerprint of the request rather than the text you typed, so the same text is not sent to them twice.
- **Your device location, if you choose "Use my location", or a point you drop on the map.** Your browser asks you before it shares your location. We use the point once to find your districts and do not store it.
- **Your district codes**, in a cookie (see section 7).

**What we do not collect on the public site**

- No account, name, or email.
- No advertising, analytics, or social media trackers.
- No comments or testimony. "Open official comment form" and "Sign up to testify" open the legislature's own site. Kestrel sends nothing for you, and that site's privacy policy applies there.

## 3. Using a workspace

**Account.** You sign in with a Click account, the same account used by Click's own app at `joinclick.co`. Click's account service runs on Supabase Auth. You can sign in with Google, with Apple, or with the email and password of an existing Click account. A new account by email is made on `joinclick.co`; signing in with Google or Apple makes a Click account the first time. Click's account service holds your password and sign-in details. Kestrel receives and stores your Click account ID, your email address, and your name, if Google or Apple gave one. [OWNER: link Click's own privacy policy for the account service, and confirm what it collects about devices and sessions.]

Deleting your Click account does not delete your Kestrel account. Ask us to delete it (section 11).

**Your first workspace.** If you are signed in without a workspace and you track a bill or follow a legislator, Kestrel makes a personal workspace for you, named with your first name (for example "Jane's workspace"), with a list called Watchlist. The name also appears in the workspace's web address on Kestrel.

**Workspace content.** We store what your team adds:

- workspace name and members, with each member's role;
- clients (a firm's client names);
- lists, bills, positions, priorities, and assignees;
- legislators the workspace follows;
- notes, on bills or on legislators, visible to the workspace or to the author only;
- amendment drafts, every saved revision, and draft comments;
- alert rules, reports, report schedules, and rendered report files.

We also record, for each member, when they last opened each bill, list, and client folder, so Kestrel can show what is new since they last looked.

**Invitations.** When an admin invites someone, we store the invitee's email address, the role, an optional client folder, the admin's optional note, who sent it, and when it expires (14 days). We store only a hash of the invitation link's secret token. The invitation email goes out through Resend and shows the workspace, the inviter, the role, and the note. The link expires after 14 days, but the invitation stays in our database until an admin revokes it, which deletes it. Sending and revoking an invitation each record the invitee's email address in the audit log, where it stays.

**Joining by email domain.** On the Team and Firm plans, an owner or admin can let colleagues join without an invitation. The domain is always the one in that owner's or admin's own email address, as Click's account service has verified it; it is never typed in. Anyone who then signs in with a verified email at that domain sees the workspace on their workspaces page and can join it as a viewer. Public email services, such as Gmail, Outlook, and Yahoo, are refused. The workspace stays open to the domain only while one of its owners or admins still has an email there. Turning it on or off, and each join, is recorded in the audit log.

**Alerts.** An alert can go to Kestrel itself (the alert bell), to email, or to Slack. For each alert, we record which rule matched, which bill event, the channel, the send status, the number of attempts, any error, the email provider's message ID, and, for the alert bell, when you marked it read. Alert emails go through Resend and include bill details, your workspace's name, and your positions and client names. On the free Public plan, alerts go to the alert bell only. We can block an address from all email; today we add addresses by hand. Automatic handling of bounces and spam complaints is planned but not built yet.

**Slack.** An owner or admin can connect a Slack channel by pasting an incoming webhook URL. We store the URL encrypted and never show it again. Alerts posted to Slack include the bill, your positions, client names, and the workspace name. Once posted, the message is in your Slack workspace, under Slack's terms and your Slack settings. Client guests' alert rules never post to Slack.

**Bill comparisons.** When a signed-in user asks Kestrel to compare bills, we record the request with that user's ID, to apply a limit of 5 comparisons a day.

**Audit log.** Changes to positions, lists and list items, members and roles, invitations, clients, followed legislators, alert rules, Slack connections, reports, amendment drafts, domain joining, and plans write a row to an audit log: who made the change, what changed (before and after), and when. Firms use it to show a client who changed a position. The web app can add rows but cannot edit or delete them.

**Billing.** Stripe handles payment. Card details go straight to Stripe; we never see or store them. When an owner starts a checkout, we give Stripe their email address and the workspace ID. We store the Stripe customer ID, subscription ID, plan, status, seat count, and the end of the current period. For invoiced customers, we give Stripe the billing email and company name, and Stripe emails the invoices.

## 4. How we use personal data

We use it to:

- run Kestrel: sign you in, show your workspace, and keep each workspace separate;
- send the alerts and invitations, and render the reports, that you or your team set up;
- bill paid plans;
- keep Kestrel secure, apply rate limits and daily limits, and investigate abuse;
- fix problems, and answer you when you contact us.

We do not use your data for advertising, and we do not sell or rent it. We do not use workspace content to train any model. [LAWYER: legal bases, if any law that requires them applies.]

## 5. Language models

Kestrel uses Google's Gemini API to write plain-language summaries, detailed summaries, and "what changed" notes for bill versions, and to compare bills. For summaries and notes, we send it only the public bill text. For a comparison, we send it only the stored summaries of the public bills being compared. We never send it workspace content, account data, or anything about you, including who asked for a comparison. Kestrel labels this text as written by a language model. The model runs on our worker server, never while you load a page.

[LAWYER: confirm the Gemini API terms Kestrel uses (paid tier), under which Google does not use the prompts to improve its products. Only public bill text and summaries of it are sent either way.] [OWNER: confirm the Gemini API key is on a paid billing account.]

A "contact your legislator" message drafter is planned but not built. If we add it, it will need sign-in, and we will update this policy before it launches.

## 6. Who else handles data

These companies and services process data for Kestrel. Each gets only what it needs.

| Service | What it does for Kestrel | Personal data it handles |
| --- | --- | --- |
| Cloudflare | Hosts the web app, pools database connections (Hyperdrive), applies rate limits, caches pages and address search answers, stores files in R2, and forwards mail sent to our crawler's contact address | IP addresses and requests; all account and workspace data in transit, through Workers and Hyperdrive; rendered reports; nightly backups of workspace data; raw copies of public source files; address search answers for one day |
| Supabase (Kestrel's database) | Hosts the Postgres database (United States, us-east-2) | All account and workspace data in section 3; Supabase keeps its own daily backups |
| Supabase (Click's account service) | Signs you in with your Click account | Your email, name, password or Google or Apple sign-in, and sessions |
| Microsoft Azure | Runs our worker server, which sends alerts, renders reports, runs backups, and reads public sources | Account emails, workspace content needed for alerts and reports |
| Our own second processing server | Reads public bill text and other public data, runs background jobs, and runs our builds, tests, and deploys | It can reach account emails, workspace content, and encrypted Slack webhook URLs. It holds the worker server's credentials, which allow full access to the database and its backups, and the keys for sending email and Slack posts. [OWNER: confirm where this server is located.] |
| Stripe | Payments, invoices, and the billing portal | Billing contact, payment details, subscription |
| Resend | Sends email: alerts, invitations, and our own system notices | Recipient email address and the message content |
| Slack | Receives alerts in a channel your admin connects | The alert content, inside your Slack workspace |
| Google (Gemini API) | Writes bill summaries and comparisons | Public bill text and summaries only, no personal data |
| Google Fonts | Serves the fonts each page uses | Your IP address and browser details, straight from your browser |
| US Census Bureau Geocoder | Turns an address into a map point and districts | The address you submit, sent from our server (it sees our server's address, not yours) |
| Photon (komoot, OpenStreetMap data) | Suggests addresses as you type, and when the Census Bureau finds none | What you type in the address box, sent from our server |
| Nominatim (OpenStreetMap Foundation) | Suggests addresses when the Census Bureau finds none | The address you submit, sent from our server, only after the Census Bureau found nothing |

Our own system alerts also go to the Kestrel team through email, ntfy, and Discord. They carry adapter names, times, and error lines, and no customer data.

[OWNER: confirm the Azure region, and whether Supabase Auth (Click's project) and Resend store data only in the United States.]

[LAWYER: whether Kestrel needs data processing agreements with each service above, and whether Kestrel must offer one to workspace customers. Photon and Nominatim are free public services with usage policies, not contracts.]

We may also share data if the law requires it, to protect people or Kestrel from harm, or as part of a sale or merger of the business. [LAWYER: wording for legal requests and business transfers.]

## 7. Cookies and browser storage

| Name | Kind | Set by | What it holds | How long |
| --- | --- | --- | --- | --- |
| `kestrel_visit` | Cookie | Kestrel | Tells a reader's browser from a scraper. It holds only `1`, the same for everyone. | 1 year |
| `kestrel_districts` | Cookie | Kestrel | Your state and district codes only, for example `wa\|congress:WA-7\|upper:34\|lower:34`. No address. | 1 year, or until you choose "Use a different address" on the Your legislators page |
| `kestrel_next` | Cookie | Kestrel | The Kestrel page to return to after you sign in with Google or Apple | 10 minutes; cleared when sign-in finishes |
| `sb-…-auth-token` | Cookie | Click's account service, through Kestrel | Your signed-in session | Up to 400 days, or until you sign out |
| `sb-…-auth-token-code-verifier` | Cookie | Click's account service, through Kestrel | A one-time code that ties a Google or Apple sign-in to your browser | Until sign-in finishes |
| Checkout and portal cookies | Cookie | Stripe, on its own pages | Payment session | Set by Stripe |
| `kestrel-theme` | Browser storage (local) | Kestrel | Your choice of light or dark colors | Until you change it or clear site data |
| `kestrel:trail` | Browser storage (this tab only) | Kestrel | The last 50 Kestrel pages you opened in this tab, so the Back link can return to them | Until you close the tab |

The district cookie cannot be read by scripts on the page, and it is sent only to Kestrel. The session cookie and the sign-in code cookie are set for `joinclick.co` and all its subdomains, so one sign-in works on both Kestrel and Click's own app, and both sites receive it. Browser storage stays in your browser and is never sent to us. We use no advertising or analytics cookies. Because pages that read the district cookie show your own legislators, we do not let a shared cache store them.

## 8. Public records about people

Kestrel publishes public records, and some of them name people.

- **Legislators and members of Congress:** name, party, district, terms, committee roles, official office contact details, official photo links, bills sponsored, and every recorded vote. These come from official rosters and open data projects (see the data accuracy statement).
- **Executive orders:** the President's and Washington's governor's orders, with the official who signed them.
- **Fiscal notes:** Washington's fiscal notes from the Office of Financial Management. We show each agency's estimate. We keep a copy of each published note, which can name the agency staff who prepared it.
- **Lobbyists:** where a state publishes lobbying reports, we plan to show the registered lobbyist or firm, the client, the period, and reported amounts. In Washington this would come from the Public Disclosure Commission. This feature is planned and not live yet.
- **Political committee money:** we plan to show contributions from political committees to legislators only, and to store no individual donors. This feature is planned and not live yet.
- **Hearing testimony:** for committee sign-in records (Washington's Committee Sign-In system), we will store organizations by name, with their position and how many people signed in for each. People who signed in as individuals will be stored only as counts. No Kestrel table holds an individual's name from a testimony record. We do this because of RCW 42.56.070, which limits the use of lists of individuals from public records for commercial purposes. We do not collect these records from the Legislature's website. We plan to ask the House and the Senate for them by public records request, without individuals' names; those requests have not been sent yet. This feature is not live yet.

[LAWYER: review the testimony feature against RCW 42.56.070(8). See the questions in the review packet.]

If you think a public record about you is wrong, the legislature or agency that published it can correct it. Tell us too, at `<contact email>`, and we will check our copy.

## 9. How long we keep data

| Data | Kept |
| --- | --- |
| Address typed into the district finder or map search | Not kept |
| Photon and Nominatim answers to an address search | 1 day, in Cloudflare's cache |
| Device location or dropped map point | Not kept |
| District cookie | 1 year on your device, or until you clear it |
| Invitation | The link expires after 14 days. The invitation stays until it is revoked, and is kept as a record once accepted. The invitee's email stays in the audit log. |
| Account and workspace content | While the account or workspace is open |
| Alert delivery records, comparison requests, audit log, rendered reports | [OWNER/LAWYER: no retention limit is set yet; choose one] |
| Nightly backup of workspace data | 30 days, then deleted |
| Database host's own backups | 7 days |
| Raw copies of public source files | Kept, so a parser fix never needs a new crawl |

When you ask us to delete an account or workspace, we mark it deleted and remove what we can; records the audit log refers to remain. Copies remain in backups until those backups expire, at most 30 days later. The audit log is append-only by design. [LAWYER: how to reconcile deletion requests with the append-only audit log, which names the person who made each change.]

## 10. Security

- Each workspace's data is fenced off in the database itself (row-level security), and the app checks the workspace again on every query.
- Slack webhook URLs are encrypted. Invitation tokens are stored only as hashes.
- Billing data can be changed only by Stripe's signed webhook.
- Code outside production is set up not to send real email, Slack posts, or charges.
- Backups are stored in a private bucket.

No system is perfectly secure. If a breach affects your personal data, we will tell you as the law requires. [LAWYER: breach notice commitments.]

## 11. Your choices

- **Alerts:** every alert email has a link that turns off that rule. You can also change rules in settings, and choose the alert bell, email, or Slack.
- **District cookie:** choose "Use a different address" on the Your legislators page, which deletes it, or clear your cookies.
- **Location and address:** your browser asks before sharing your location. You can always type an address instead. There is no way to turn off address suggestions today: once you have typed 4 characters and paused, what you have typed goes to Photon, whether or not you pick a suggestion. [OWNER: decide whether to offer a way to turn suggestions off.]
- **See, fix, or delete your data:** email `<contact email>`. Self-serve account deletion and data export are not built yet, so we handle these requests by hand. Workspace owners can also remove members and content.
- **Workspace content:** a workspace belongs to its owner's organization. If you ask us to delete content in a workspace you do not own, we may refer you to the workspace owner. [LAWYER: who is the controller of workspace content (the customer or Click), and how that affects these requests.]

[LAWYER: list any state-law rights (access, deletion, correction, opt-out) and the response deadline.]

## 12. Children

Kestrel is built for professionals and adults. We do not knowingly collect personal data from children. [LAWYER: age threshold and wording.]

## 13. Where data is stored

Kestrel is run from the United States. Our database is in the United States. Cloudflare serves pages from locations around the world. [LAWYER: wording for visitors outside the United States.]

## 14. Changes to this policy

We will post any change here with a new date. For a change that matters, we will also email account holders before it takes effect.

## 15. Contact

Click Platforms LLC
[OWNER: mailing address]
`<contact email>`
