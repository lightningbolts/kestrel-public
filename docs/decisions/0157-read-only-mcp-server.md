# 0157 A read-only MCP server, free for public bills and paid for workspaces

Status: accepted (2026-11-27). The owner answered the open questions, below, and dropped the pilot condition. K-160 builds it; `docs/decisions/0262-mcp-server-build-choices.md` records the choices made while building it.

## Context

Lobbyists and their staff already draft client updates and research bills in AI assistants such as Claude and ChatGPT. The Model Context Protocol (MCP) lets those assistants call a remote server's tools, so an assistant could ask Kestrel "what moved on my lists this week" and get back cited, current data instead of guessing.

### Competitors (checked 2026-11-26)

| Product | MCP or AI-assistant access | How sure |
| --- | --- | --- |
| FiscalNote PolicyNote | An official PolicyNote MCP server covering Congress, all 50 states, and over 100 countries. MCP support was added to the PolicyNote API in a release dated 2026-03-02, and a listing in the OpenAI app store followed around 2026-03-25. Press coverage says it is also in Claude's connector directory and that access depends on the subscription. | Several press releases and FiscalNote's own product page agree. Its pages refused automated fetches (HTTP 403), so the sign-in method, read-only scope, and price are not confirmed. |
| Politico Pro | A beta "Energy MCP" for paying Pro Energy subscribers, for Claude, ChatGPT, and Microsoft Copilot. It brings in Politico's journalism, not bill data. | One trade article (A Media Operator, 2026-11-16). The primary announcement was not found. |
| Quorum | No MCP server found. It sells the Quincy assistant inside its own app (Quincy 2.0, 2025-01-30), agents, a programmatic API, and "human-verified policy data for integration into AI systems." | Quorum's own pages. |
| Plural Policy | No MCP server or assistant connector found. It offers bulk data and an API for data teams, and its AI summaries run inside its own app. Pricing (page dated 2026-11-09): Essential $609 a year per seat with no AI, Professional from $5,000 a year, Enterprise custom. | Plural's own pages. Its "Tools & API" page was not read. |
| Bloomberg Government | No MCP server found. Bloomberg Law, a separate product, has a Claude connector for court dockets. | Search only. |
| BillTrack50, MultiState, State Affairs Pro, LegiStorm | Nothing found. | Search only. |
| Community and government servers | Open-source MCP servers wrap LegiScan (each user supplies their own LegiScan key), the Congress.gov API (needs an api.data.gov key), Open States, and Washington's Legislative Web Services. GPO has run a GovInfo MCP public preview since 2026-01-22. Gavelin offers state hearing transcripts over MCP. | Registry listings and the GovInfo page. Most have few users. |

What this means for Kestrel:
- An MCP server is not a differentiator. The largest incumbent already ships one, so for firms that compare tools it is expected.
- What Kestrel can still offer is price and speed. PolicyNote is sold to enterprises, and Plural's AI starts at $5,000 a year, while Kestrel's Team tier is $1,500 a year and its fast adapters update in minutes. Workspace tools (lists, alerts, events) are something no community server can offer.
- The community servers show demand for free bill data in assistants, but each one needs a user's own key and a technical setup. A keyless, hosted public tool for Kestrel's free bill data would beat them on setup, which bears on open question 4.

The spec does not cover a machine interface to Kestrel. The rules it touches are AGENTS.md rules 15 to 17 (row-level security, the shared workspace helper, auth and rate limits by default), rule 25 (no heavy queries on request), the client guest boundary (spec section 12), and the tier table (spec section 11). The model work happens in the user's own assistant, so the MCP server makes no language model calls of its own, and spec rule 12.3 does not apply.

## Decision

1. **One remote endpoint.** The web app serves MCP at `/mcp` on the same Worker, over the Streamable HTTP transport, stateless: every tool call is one request. There is no separate service.

2. **Sign-in by OAuth 2.1, mapped to the existing user.** An assistant connects through the authorization code flow with PKCE, which the MCP spec requires for remote servers. The user signs in with their existing Kestrel account and approves the connection. The access token resolves to the same `app.users` id the website uses, so every tool runs through `asUser` or `inWorkspace` in `apps/web/lib/db`, with `set_config('app.user_id', ..., true)` inside a transaction, exactly like a page. No tool writes its own SQL around those helpers.
   - The OAuth discovery documents (`/.well-known/oauth-protected-resource` and, if Kestrel hosts it, `/.well-known/oauth-authorization-server`) are public routes and go through `public()`. `/mcp` itself is not public: without a valid token it returns 401, and the auth sweep covers it.
   - A user sees each connected assistant in their account settings and can revoke it. A grant and a revoke each write one row to `app.audit_log`.

3. **Access by tier: free public bill tools, paid workspace tools, guests never.** The free tier exists to bring in users who then pay. It must never cost enough to matter or slow down paying users.

   | Tier | Tools | Daily cap per user (starting guess) |
   | --- | --- | --- |
   | Public (free account) | `search_bills`, `get_bill`, `get_vote`, and `get_bill_text` with a 5,000-character cap a call | 100 calls |
   | Advocate | The public tools at full caps, plus `list_workspaces`, `get_list`, and `recent_events` for the user's own lists | 1,000 calls |
   | Team and Firm | Every tool, for every workspace the user belongs to | 5,000 calls |

   - **A free Kestrel account is required.** There is no anonymous access. That gives each free user a cap to count against, and an email address that is the start of the path to a paid plan.
   - **What stays paid.** Lists, alerts, and events (Advocate and up) are the reason to upgrade, so the free tier never gets them. The same goes for team workspaces and everything spec section 11 already sells at a tier: money-next-to-votes detail and dashboards (Team), predictions and client tools (Firm). The free tier gets the same data and the same freshness as the free public pages, never less, because the public site already gives that away.
   - **The free tier reads only the shared public cache.** Free calls read through `sharedRead` (decision 0035, 300 seconds), so a popular bill costs one database read per cache window however many assistants ask for it. Only paid calls may go past the cache.
   - **A global switch for free traffic.** When free calls across all users pass a daily total (a starting guess of 50,000), or when the database is under load (the health check from spec section 12), free calls get a "try again later" error and paid calls carry on. Free traffic can never force a bigger Supabase compute size.
   - **The upgrade path is stated plainly.** When a free user reaches the cap, or asks for a tool their tier doesn't have, the error names the plan that includes it and links to the pricing page. Tool descriptions list the paid tools, so the assistant can tell the user what an upgrade adds. Results carry no ads or filler.
   - **Workspace checks.** A tool that reads a workspace checks the workspace's `plan` against the table above and the caller's role is `owner`, `admin`, `editor`, or `viewer`. A `guest` membership gets a clear error, so the client guest boundary does not depend on each tool.

4. **Read-only tools, version 1.**

   | Tool | Returns | Cap |
   | --- | --- | --- |
   | `search_bills` | Bills matching words or a bill number, with jurisdiction, session, title, and last action | 25 a call |
   | `get_bill` | Status, sponsors, latest actions, versions, roll calls (Aye and Nay counts), source link | 50 actions |
   | `get_bill_text` | One version's text, by section or character range | 20,000 characters a call |
   | `get_vote` | One roll call, member by member, with party and position | One roll call |
   | `list_workspaces` | The caller's Advocate, Team, and Firm workspaces and their lists | None needed |
   | `get_list` | A list's bills with their last action and stage | 200 bills |
   | `recent_events` | `core.bill_events` for bills on the workspace's lists since a date | 100 a call, 30 days back |

   - Every result carries `source` (the official URL) and `as_of` (the fetch or detection time), the same rule as every panel on the site. Votes say Aye and Nay.
   - Testimony appears only as organization names and counts, which is all `core` stores (rule 11).
   - Tools read the same tables and indexes the pages read, and every one is capped, so a loop of calls costs no more than a user paging through the site (rule 25).
   - Notes, amendment drafts, client records, and every write (adding to a list, editing a note) stay out of version 1.

5. **Rate limits.** A separate `MCP_RATE_LIMITER` binding allows 60 tool calls a minute per paid user and 20 per free user, below the 300 a minute for pages, because an assistant calls tools in loops. The daily caps in point 3 guard against bulk copying of the normalized data. Kestrel's data is its product, and a free bulk feed would undercut the paid tiers.

6. **Untrusted text is labeled.** Bill text, action descriptions, and testimony organization names come from outside sources and may hold text written to steer an assistant. Tool results return them as data fields, never inside the tool's description or instructions. Because version 1 writes nothing, such text cannot make Kestrel do anything.

7. **Cost is measured from day one.** Each tool call adds to a daily count per tier and per tool. The health page shows free calls, paid calls, and the share of free calls served from cache. The caps and the global switch are starting guesses, and these counts are how they get tuned. A rough ceiling: at 50,000 free calls a day, nearly all from cache, the Worker cost is well under $1 a month, within the Workers Paid plan the site already pays for. The database is the real limit, which is why free calls read only from cache.

## Consequence

- Kestrel matches FiscalNote's PolicyNote MCP at a far lower price, which removes a reason a firm might pick the incumbent.
- Team and Firm workspaces gain a feature they can use from the assistant they already have, at almost no running cost to Kestrel: no model calls, and Worker CPU per call similar to a page load.
- OAuth is a new sign-in surface. It needs its own tests (token for the wrong user, revoked token, expired token) next to the auth sweep.
- The tool names and result shapes become a public contract. Changing one later can break users' saved assistant setups, so a field is added, never renamed or removed, without a version bump.
- The free tier is a sign-up path. Every free MCP user is a Kestrel account, and the paid tools they see but cannot use show what upgrading adds. Whether it works shows in how many free MCP accounts move to a paid plan, which the pilot should track.
- A free bill tool with no API key of the user's own makes the open-source LegiScan and Congress.gov servers unnecessary for most users.
- Writes, notes, and client tools each need their own decision.

## Answers (owner, 2026-11-27)

1. **Who issues the tokens.** The Worker issues them itself with `@cloudflare/workers-oauth-provider` (MIT, about 0.5 MB installed). Grants live in Workers KV. The user signs in through the normal Kestrel sign-in, and the token maps to the `app.users` id.
2. **Dependencies.** No MCP SDK and no `agents` package. A small hand-written JSON-RPC handler serves `initialize`, `tools/list`, and `tools/call` over stateless Streamable HTTP.
3. **The caps.** 100, 1,000, and 5,000 calls a day for free, Advocate, and Team or Firm. A global switch for free calls at 50,000 a day, plus the database health check. The counts live in Cloudflare KV, not in an `app` table.
4. **Advocate's share.** Advocate gets its own lists and events.
