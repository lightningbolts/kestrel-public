# 0705 MCP workspace insight tools and prompts

Date: 2026-12-09

Task: K-732. Builds on decisions 0157, 0262, 0702, and 0703.

## Context

K-730 gave the MCP server free tools for the public site. The workspace dashboard already reads
precomputed Team and Firm rows through `insights()` and `pipelineTrends`, but an assistant could not
read them. The server also had no prompts: an assistant could call tools, but a user had to know
which tools to combine.

Decision 0157 says the tool contract only grows by adding, and that workspace tools check both the
workspace plan and the caller's role. The subject prompts of decision 0702 already hold the
neutrality and Aye/Nay rules, so a second copy would drift.

## Decision

1. **Two workspace tools.** `get_workspace_insights` takes a workspace and an optional panel;
   `get_workspace_trends` takes a workspace, an optional side, and up to 120 days. Both run inside
   `asUser` and `bindWorkspace`, read through `insights()` and `pipelineTrends`, and refuse a guest
   before any read, exactly as `get_list` and `recent_events` do. Each result carries `source` and
   `as_of` (the newest `computed_at` among the panels it returns), the workspace as its slug plus
   `workspace_name` and `workspace_url`, and the panel's sources. Insights returns at most 50 rows
   per panel and carries `total` and `truncated` beside each panel, so `cap` means the row cap on
   this tool as it does on the others. Trends filters on a calendar cutoff, so `days: 7` covers the
   last seven days even when some of them have no daily row; its `bill_count_120d` always covers
   the full 120-day window the grouped read returns, whatever `days` asks for.
2. **Team and Firm workspaces only.** The tools are in `WORKSPACE_TOOLS`, so every paid tier lists
   them as the existing paid list. The workspace's plan is the gate: an Advocate (or free)
   workspace gets a plan error naming Team, and no read runs. This keeps the K-160 tool-list shape
   (paid tiers list `ALL_TOOLS`) while the Team and Firm dashboards stay the only readable rows.
   A free caller asking for either tool gets the same Team error, not the Advocate error for lists.
3. **Prompts in the same hand-written handler.** `initialize` advertises `prompts` beside `tools`.
   `prompts/list` and `prompts/get` sit in `lib/mcp/server.ts`, with no SDK (decision 0157, answer 2).
   Free plans and Advocate get `brief_legislator`, `explain_roll_call`, and `explain_dashboard`;
   Team and Firm add `weekly_client_update`, whose two core tools need a Team or Firm workspace.
4. **Prompt text reuses the subject registry.** Each prompt imports `SUBJECT_RULES` and the
   matching `SUBJECT_TASKS` instruction by reference, then names the Kestrel tools to call. A short
   definition before the rules says the `<facts>` are the named tools' results, so the reused rules
   and the prompt never give conflicting orders. No rule text is copied. New routing and
   description prose is a `// COPY: Neon` placeholder.
5. **Prompt arguments are validated, never trusted.** A person, vote, or list id must be a UUID; a
   dashboard scope is a two-letter code; a workspace is a slug. A bad or missing argument, or an
   unknown prompt name, is a JSON-RPC invalid-params error.
6. **Prompts count against the same daily caps and per-minute limits as tool calls.** A successful
   `prompts/get` bumps the user's day and the tier total through `Usage.record`, with `tool: null`,
   so it adds no tool-total KV key. A prompt reads no database and runs on the user's own model, so
   it does not trip the free database switch. A plan, per-minute limit, or daily cap is an
   application error (`-32000`), leaving `-32602` for an unknown name or bad argument.
7. **No migration.** The tools read existing `app.ws_pipeline`, `app.ws_panels`, and
   `app.ws_pipeline_daily` rows through their existing indexes; prompts are static text.

## Consequence

- An assistant can summarize a Team or Firm workspace from the same precomputed rows its dashboard
  shows, with no new model cost to Kestrel.
- The new tool names and prompt names become part of the public contract: add, never rename.
- A prompt's daily count is not split by prompt name on `/health`; it shows in the tier totals.
- An Advocate user sees the two tools in `tools/list` as an upgrade path, but is not offered the
  weekly update prompt (its core reads need Team); a call on an Advocate workspace returns the Team
  plan error.
- A large Firm workspace's insights stay bounded: 50 rows per panel, with `total` and `truncated`
  showing when more exist.
