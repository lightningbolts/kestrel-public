// The explorer's question buttons (K-958, decision 0860). Each question is a set of link kinds, so
// asking one sets the filters, and its id is the `ask` value in the address. Only questions the
// loaded map can answer are offered, and the page opens on the one with the strongest answer.
import type { ConnectionEdge, ConnectionEdgeKind, ConnectionNode, ConnectionsGraph, EntityKind, Scope } from "@/lib/data/connections";

export type Question = { id: string; label: string; kinds: readonly ConnectionEdgeKind[] };

/** Every link at once. */
export const EVERYTHING = "all";

/** A question opens the page only when it has this many links; below it, the fullest one does. */
export const STRONG_ANSWER = 3;

/** A map with this many records or fewer around its center already fits, so it opens whole. */
export const SMALL_MAP = 6;

// In the order the page prefers to open on (decision 0860).
const BY_KIND: Record<Exclude<EntityKind, "rule"> | "rulemaking" | "section", readonly Question[]> = {
  bill: [
    { id: "working", label: "Who is working on it?", kinds: ["lobbied", "testified", "lobbyist_bill"] },
    { id: "crossed", label: "Who crossed party lines?", kinds: ["vote_break"] },
    { id: "law", label: "What law does it change?", kinds: ["statute"] },
    { id: "like", label: "What is like it?", kinds: ["similar", "companion", "policy_same", "policy_opposing"] },
  ],
  person: [
    { id: "votes", label: "Who votes like them?", kinds: ["votes_with"] },
    { id: "broke", label: "Where did they break with their party?", kinds: ["vote_break"] },
    { id: "sponsored", label: "What have they sponsored?", kinds: ["sponsor"] },
  ],
  organization: [
    { id: "lobbies", label: "What do they lobby on?", kinds: ["lobbied", "testified"] },
    { id: "hires", label: "Who lobbies for them?", kinds: ["lobbyist_for"] },
    { id: "agencies", label: "Which agencies?", kinds: ["agency_lobbied"] },
  ],
  lobbyist: [
    { id: "clients", label: "Who do they lobby for?", kinds: ["lobbyist_for"] },
    { id: "bills", label: "Which bills?", kinds: ["lobbyist_bill"] },
  ],
  rulemaking: [
    { id: "law", label: "Which law is behind it?", kinds: ["rule_statute", "rule_bill"] },
    { id: "sections", label: "What sections change?", kinds: ["rule_section"] },
  ],
  section: [
    { id: "law", label: "Which law is behind it?", kinds: ["section_statute"] },
    { id: "changes", label: "Which rulemakings change it?", kinds: ["rule_section"] },
  ],
  agency: [
    { id: "rules", label: "What rules has it filed?", kinds: ["agency_rule"] },
    { id: "lobbied", label: "Who lobbied it?", kinds: ["agency_lobbied"] },
  ],
  statute: [
    { id: "bills", label: "Which bills change it?", kinds: ["statute"] },
    { id: "rules", label: "Which rules rest on it?", kinds: ["rule_statute", "section_statute"] },
  ],
  committee: [
    { id: "members", label: "Who sits on it?", kinds: ["committee_member"] },
  ],
};

export function questionsFor(node: Pick<ConnectionNode, "kind" | "ruleType">): readonly Question[] {
  if (node.kind === "rule") return BY_KIND[node.ruleType === "section" ? "section" : "rulemaking"];
  return BY_KIND[node.kind];
}

type Loaded = Pick<ConnectionsGraph, "center" | "edges">;

const touches = (edge: ConnectionEdge, key: string) => edge.from === key || edge.to === key;

function links(graph: Loaded, question: Question): number {
  return graph.edges.filter((e) => touches(e, graph.center.key) && question.kinds.includes(e.kind)).length;
}

/** The questions the loaded map answers, in their fixed order. */
export function answerable(graph: Loaded): Question[] {
  return questionsFor(graph.center).filter((q) => links(graph, q) > 0);
}

/**
 * The question to open on: the one asked for when the map can answer it; else, on a map too large
 * to read whole, the first in order with a strong answer, or the one with the most links.
 */
export function openingQuestion(graph: Loaded, asked: string | null): string {
  const open = answerable(graph);
  if (asked === EVERYTHING || open.some((q) => q.id === asked)) return asked!;
  const around = new Set(graph.edges.flatMap((e) => [e.from, e.to]));
  around.delete(graph.center.key);
  if (open.length === 0 || around.size <= SMALL_MAP) return EVERYTHING;
  const strong = open.find((q) => links(graph, q) >= STRONG_ANSWER);
  return (strong ?? open.reduce((a, b) => (links(graph, b) > links(graph, a) ? b : a))).id;
}

/** The link kinds a question shows; null is every kind. */
export function questionKinds(graph: Loaded, ask: string): ReadonlySet<ConnectionEdgeKind> | null {
  const q = questionsFor(graph.center).find((x) => x.id === ask);
  return q ? new Set(q.kinds) : null;
}

/** A question's own address: the record, the scope and workspace in use, and what is asked. */
export function questionHref(center: Pick<ConnectionNode, "kind" | "id">, ask: string, scope: Scope, workspace: string | null, view: string): string {
  const qs = new URLSearchParams({ kind: center.kind, id: center.id, scope });
  if (workspace) qs.set("ws", workspace);
  qs.set("ask", ask);
  if (view !== "auto") qs.set("view", view);
  return `/connections?${qs.toString()}`;
}
