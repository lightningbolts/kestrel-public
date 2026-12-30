import type { ConnectionsGraph, EntityKind } from "@/lib/data/connections";
import type { SearchItem } from "@/lib/search";

export type Picked = { kind: EntityKind; id: string; label: string; context?: string };

/** Every kind a pick may hold; anything else in storage is dropped (K-943 adds the last four). */
const PICK_KINDS: readonly string[] = ["bill", "person", "committee", "statute", "organization", "lobbyist", "rule", "agency"];

function toEntity(item: SearchItem): Picked | null {
  const { id, title, number, context } = item;
  const label = number ? `${number} ${title}` : title;
  // Lobbying search rows (K-939) are organizations or lobbyists and firms, told apart by address.
  if (item.kind === "lobbying") {
    if (item.href.startsWith("/lobbying/orgs/")) return { kind: "organization", id, label: title, context };
    if (item.href.startsWith("/lobbying/lobbyists/")) return { kind: "lobbyist", id, label: title, context };
    return null;
  }
  // The rules search K-941 adds: a filing opens its rulemaking, a code node opens itself.
  const kind = item.kind as string;
  if (kind === "rules" && /^[0-9a-f-]{36}$/i.test(id)) return { kind: "rule", id, label, context };
  if (kind === "agencies" && /^[0-9a-f-]{36}$/i.test(id)) return { kind: "agency", id, label: title, context };
  if (item.kind === "bills") return { kind: "bill", id, label, context };
  if (item.kind === "legislators") {
    return { kind: "person", id, label: title, context: [context, item.suffix].filter(Boolean).join(", ") };
  }
  if (item.kind === "committees") return { kind: "committee", id, label: title, context };
  if (item.kind === "statutes" && /^[0-9a-f-]{36}$/i.test(id)) return { kind: "statute", id, label, context };
  return null;
}

export function orderOptions(items: SearchItem[], query: string): Picked[] {
  const exact: Picked[] = [];
  const rest = new Map<EntityKind, Picked[]>();
  const name = query.trim().replace(/\s+/g, " ").toLowerCase();
  for (const item of items) {
    const pick = toEntity(item);
    if (!pick) continue;
    if ((pick.kind === "bill" && item.exact) || (pick.kind === "person" && pick.label.toLowerCase() === name)) {
      exact.push(pick);
    } else {
      const group = rest.get(pick.kind) ?? [];
      group.push(pick);
      rest.set(pick.kind, group);
    }
  }
  const result = [...exact];
  for (let i = 0; i < 8 && result.length < 8; i++) {
    for (const group of rest.values()) {
      const option = group[i];
      if (option) result.push(option);
    }
  }
  return result.slice(0, 8);
}

export function neighbors(graph: ConnectionsGraph, center: Picked): Picked[] {
  const key = graph.center.key;
  if (key !== `${center.kind}:${center.id}`) return [];
  const adjacent = new Set<string>();
  for (const edge of graph.edges) {
    if (edge.from === key) adjacent.add(edge.to);
    if (edge.to === key) adjacent.add(edge.from);
  }
  return graph.nodes.filter(n => n.key !== key && adjacent.has(n.key)).slice(0, 6)
    .map(({ kind, id, label, sublabel }) => ({ kind, id, label, context: sublabel }));
}

const same = (a: Picked, b: Picked | null | undefined) => !!b && a.kind === b.kind && a.id === b.id;

/**
 * The suggestions an empty picker shows: records from the current map, then recent picks, never
 * the record already picked here or in the other field, and never one record twice.
 */
export function suggestionList(
  map: Picked[],
  recent: Picked[],
  exclude: (Picked | null | undefined)[],
): { map: Picked[]; history: Picked[] } {
  const keep = (p: Picked) => !exclude.some(x => same(p, x));
  const shown = map.filter(keep);
  return { map: shown, history: recent.filter(p => keep(p) && !shown.some(n => same(p, n))) };
}

export function mergeRecent(recent: Picked[], pick: Picked): Picked[] {
  const { kind, id, label, context } = pick;
  return [{ kind, id, label, context }, ...recent.filter(p => p.kind !== kind || p.id !== id)].slice(0, 5);
}

export function readRecent(raw: string | null): Picked[] {
  try {
    const items: Picked[] = JSON.parse(raw ?? "[]");
    return items.filter(p => PICK_KINDS.includes(p.kind)
      && typeof p.id === "string" && typeof p.label === "string" && typeof p.context === "string")
      .reduceRight(mergeRecent, [] as Picked[]);
  } catch {
    return [];
  }
}

/**
 * The search picks plus the explorer's own rules and agencies picks (K-943): the global search's
 * order first, then up to four rules and agencies, with no record twice and at most ten in all.
 */
export function withRulePicks(found: Picked[], rules: Picked[], max = 10): Picked[] {
  const extra = rules.filter((r) => PICK_KINDS.includes(r.kind) && !found.some((f) => same(r, f))).slice(0, 4);
  return [...found.slice(0, max - extra.length), ...extra];
}
