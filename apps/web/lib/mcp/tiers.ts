// Who may call which MCP tool, and how often (decision 0157, point 3 and the owner's answers).
import type { Plan } from "@kestrel/schema/app";

export type Tier = Plan;

/** The four bill tools every free account may call. */
const BILL_QUERY_TOOLS = ["search_bills", "get_bill", "get_bill_text", "get_vote"] as const;

/** The public data tools that come with a free account (K-730). */
export const PUBLIC_TOOLS = [
  "search_people",
  "get_person",
  "get_person_votes",
  "get_committee",
  "get_hearings",
  "get_dashboard",
  "get_trends",
  "get_district",
  "get_ai_answers",
] as const;

/**
 * The four precise public lookup tools (K-734): filtered bill search, exact counts, vote
 * comparison, and lobbying filings. They read public data only, so every free account gets them.
 * They are kept apart from PUBLIC_TOOLS because that list names the nine K-730 tools exactly, and
 * K-730's test pins each of their descriptions and caps; the four are still free and are listed
 * with the free tools.
 */
export const LOOKUP_TOOLS = ["find_bills", "count_bills", "compare_votes", "find_lobbying"] as const;

/** The four rule and organization tools (K-944, decision 0845): public records, so free. */
export const RULE_TOOLS = ["find_rules", "get_rule", "get_organization", "get_agency"] as const;

/** The free tools: the four bill tools, the nine public tools, the lookup tools, then the rule tools. */
export const BILL_TOOLS = [...BILL_QUERY_TOOLS, ...PUBLIC_TOOLS, ...LOOKUP_TOOLS, ...RULE_TOOLS] as const;

/** The paid workspace tools, including the two Team and Firm insight tools (K-732). */
export const INSIGHT_TOOLS = ["get_workspace_insights", "get_workspace_trends"] as const;
export const WORKSPACE_TOOLS = ["list_workspaces", "get_list", "recent_events", ...INSIGHT_TOOLS] as const;
export type ToolName = (typeof BILL_TOOLS)[number] | (typeof WORKSPACE_TOOLS)[number];
/**
 * Every tool in tools/list order: the free tools main had, the workspace tools, then the four
 * lookup tools appended by K-734. It is not [...BILL_TOOLS, ...WORKSPACE_TOOLS] because the
 * lookup tools are appended after the workspace tools in TOOLS.
 */
export const ALL_TOOLS: readonly ToolName[] = [
  ...BILL_QUERY_TOOLS,
  ...PUBLIC_TOOLS,
  ...WORKSPACE_TOOLS,
  ...LOOKUP_TOOLS,
  ...RULE_TOOLS,
];

/** Tool calls a user may make in one UTC day, by their highest plan (answer 3). */
export const DAILY_CAP: Record<Tier, number> = { public: 100, advocate: 1_000, team: 5_000, firm: 5_000 };

/** Free calls across all users in one UTC day before free calls are turned away (answer 3). */
export const FREE_DAILY_TOTAL = 50_000;

/** Calls a minute per user (decision 0157, point 5): MCP_RATE_LIMITER and MCP_FREE_RATE_LIMITER. */
export const PER_MINUTE: Record<"paid" | "free", number> = { paid: 60, free: 20 };

/** Characters of bill text a call returns (decision 0157, point 4). */
export const TEXT_CAP: Record<"paid" | "free", number> = { paid: 20_000, free: 5_000 };

const RANK: Record<Tier, number> = { public: 0, advocate: 1, team: 2, firm: 3 };

export function isPaid(tier: Tier): boolean {
  return tier !== "public";
}

/** The higher of two plans. */
export function higher(a: Tier, b: Tier): Tier {
  return RANK[a] >= RANK[b] ? a : b;
}

/** The tools a tier lists and may call: free users get the free tools (the bill and public tools). */
export function toolsFor(tier: Tier): readonly ToolName[] {
  return isPaid(tier) ? ALL_TOOLS : BILL_TOOLS;
}

/** The plans whose workspaces the workspace tools read. A free workspace's lists stay in the app. */
export const WORKSPACE_PLANS: readonly Tier[] = ["advocate", "team", "firm"];

/** The plans whose workspaces carry the precomputed insight dashboards (K-732). */
export const INSIGHT_PLANS: readonly Tier[] = ["team", "firm"];

export const PLAN_NAMES: Record<Tier, string> = { public: "Public", advocate: "Advocate", team: "Team", firm: "Firm" };

/** Where an error sends someone to compare plans. */
export function pricingUrl(origin: string): string {
  return `${origin}/for-organizations#plans`;
}

/** The error text for a tool, a cap, or a workspace the caller's plan does not cover. */
export function planError(kind: "tool" | "cap" | "workspace", tier: Tier, origin: string): string {
  const link = pricingUrl(origin);
  if (kind === "cap") {
    const next: Tier = tier === "public" ? "advocate" : tier === "advocate" ? "team" : tier;
    const more = next === tier ? "" : ` The ${PLAN_NAMES[next]} plan allows ${DAILY_CAP[next].toLocaleString("en-US")} a day.`;
    return `You have used today's ${DAILY_CAP[tier].toLocaleString("en-US")} Kestrel calls on the ${PLAN_NAMES[tier]} plan. The count starts again at midnight UTC.${more} Plans: ${link}`;
  }
  if (kind === "tool" || tier === "public") {
    return `Lists and events come with the Advocate plan ($25 a month) and up. Plans: ${link}`;
  }
  return `This workspace is on the free plan, so its lists and events are not open to assistants. The Team plan opens a shared workspace, and Advocate a personal one. Plans: ${link}`;
}

/** The error for the Team and Firm insight tools on another plan (K-732). */
// COPY: Neon
export function insightPlanError(origin: string): string {
  return `Workspace insights and trends come with the Team plan. Plans: ${pricingUrl(origin)}`;
}

/** The error for the Team and Firm weekly client update prompt (K-732). */
// COPY: Neon
export function promptPlanError(origin: string): string {
  return `The weekly client update prompt comes with the Team plan. Plans: ${pricingUrl(origin)}`;
}
