// What a comparison can cost (K-1185, K-1186), told before it starts and held to by the server.

/** States whose second look shares one call, when the reader asks for fewer requests (K-1186). */
export const TOGETHER = 5;
/**
 * The most calls these states take, read together: a first look each, one more each at answers that
 * failed a check, the second look, which states read together share and may repeat once, and the third
 * at what the two left open, shared the same way (K-1212).
 */
export const mostCalls = (states: number): number => (states === 1 ? 4 : states * 2 + 3);

/** The most calls a plan takes: the draft, one more when it is refused, and those that settle it on the law (K-1205). */
export const PLAN_CALLS = 4;

const groups = (states: number, fewer: boolean): number[] =>
  Array.from({ length: Math.ceil(states / (fewer ? TOGETHER : 1)) }, (_, i) => Math.min(fewer ? TOGETHER : 1, states - i * (fewer ? TOGETHER : 1)));

/**
 * The requests a run makes: when every quote holds at once and the looks differ somewhere in each group, and at the most. `plan`: the
 * questions are still to be chosen and their
 * words tried on the codes, which takes two calls, and one more each when a model first refuses (K-1187)
 * or breaks a rule code can see (K-1189). A state that fails is tried once more, which is not counted here (K-1205).
 */
export function requests(states: number, plan: boolean, fewer = false): { usual: number; most: number } {
  const g = groups(states, fewer);
  return { usual: states + g.length * 2 + (plan ? 2 : 0), most: g.reduce((n, size) => n + mostCalls(size), 0) + (plan ? PLAN_CALLS : 0) };
}

/**
 * Whole comparisons a person may begin in any 7 days, by the best plan among their workspaces
 * (K-1193, decision 0969). The calls go to their own AI provider; what this spares is Kestrel's database.
 */
export const LAW_WEEKLY = { public: 20, advocate: 40, team: 100, firm: 300 } as const;
/** Calls one comparison may make: about twice the most every state can take, so tries at failed states fit. */
export const LAW_RUN_CALLS = 400;
/** Where a reader stands. `begun`: this topic is one of theirs already, so going on is not counted. */
export type LawAllowance = { limit: number; used: number; begun: boolean; next: string | null };
