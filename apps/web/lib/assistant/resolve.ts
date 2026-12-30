import { stateCode } from "./coerce";
import { widenEmptySearch } from "./widen";

// K-803: small models name things the way people do ("HB 1960", "A 11560", "Chris Corry"), not by
// Kestrel's ids. Before a lookup runs, a bill_id or person_id that is not an id is resolved here
// with the same search tools the site uses, so a name or a bill number works in one call.
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Plain-language argument names a model reaches for, mapped onto the id they stand for. */
const ALIASES: Record<string, { field: "bill_id" | "person_id"; keys: string[] }> = {
  bill: { field: "bill_id", keys: ["bill", "identifier", "bill_number", "number", "query"] },
  person: { field: "person_id", keys: ["person", "name", "legislator", "member", "query"] },
};

/** Argument names the server reads for a tool besides its schema's own (K-804): the handle aliases
 * and a state for the lookups that take a bill or a person, so a client never refuses them. */
export function handleArgumentNames(tool: string): string[] {
  if (LIST_TOOLS.has(tool)) return LIST_KEYS;
  if (COMMITTEE_TOOLS.has(tool)) return [...COMMITTEE_KEYS, "state"];
  const field = NEEDS[tool];
  if (!field) return [];
  return [...ALIASES[field === "bill_id" ? "bill" : "person"]!.keys, "state"];
}

/** Which id each lookup takes, so a handle can be resolved for it. */
const NEEDS: Record<string, "bill_id" | "person_id"> = {
  get_bill: "bill_id",
  get_bill_text: "bill_id",
  get_vote: "bill_id",
  // K-814: "Who is lobbying on Washington HB 1960?" sent the bill number, and the call failed until
  // the model searched; the filing search takes the bill the same way the bill tools do.
  find_lobbying: "bill_id",
  get_person: "person_id",
  get_person_votes: "person_id",
  // K-818: "Compare how Chris Corry and Drew Stokesbary voted" sent person_id "chris_corry".
  compare_votes: "person_id",
};

export type Candidate = Record<string, unknown>;
export type Resolved =
  | { kind: "ok"; args: Record<string, unknown> }
  | { kind: "choose"; field: string; query: string; candidates: Candidate[] }
  | { kind: "none"; field: string; query: string };

type Search = (name: "search_bills" | "search_people" | "list_workspaces" | "find_committees" | "get_person_votes", args: Record<string, unknown>) => Promise<unknown>;

const squash = (s: string) => s.toUpperCase().replace(/[^A-Z0-9]/g, "");

/**
 * Move an alias onto its id field, then resolve a non-id value with search. Returns the arguments
 * to run the tool with, a short list to choose from, or that nothing matched.
 */
export async function resolveHandles(tool: string, input: Record<string, unknown>, search: Search): Promise<Resolved> {
  const field = NEEDS[tool];
  if (!field) return { kind: "ok", args: input };
  const args = { ...input };
  const alias = ALIASES[field === "bill_id" ? "bill" : "person"]!;
  // get_vote takes a vote_id directly; only a bill handle needs resolving there.
  if (tool === "get_vote" && typeof args.vote_id === "string" && UUID.test(args.vote_id)) return { kind: "ok", args };
  if (typeof args[field] !== "string" || !String(args[field]).trim()) {
    const from = alias.keys.find((k) => typeof args[k] === "string" && String(args[k]).trim());
    if (from) args[field] = args[from];
    else if (tool === "get_vote" && typeof args.vote_id === "string") return { kind: "ok", args };
  }
  for (const k of alias.keys) delete args[k];
  let state = typeof args.state === "string" ? stateCode(args.state) ?? undefined : undefined;
  delete args.state;
  let value = typeof args[field] === "string" ? String(args[field]).trim() : "";
  // "WA HB 1960" or "Washington HB 1960": a leading state before a bill number is the state.
  const prefixed = field === "bill_id" ? /^([A-Za-z][A-Za-z .]*?)\s+([A-Za-z]{1,6}\.?\s*\d.*)$/.exec(value) : null;
  const prefixState = prefixed ? stateCode(prefixed[1]!) : null;
  if (prefixed && prefixState && !UUID.test(value)) { state ??= prefixState; value = prefixed[2]!.trim(); }
  if (!value || UUID.test(value)) return { kind: "ok", args };
  // A name written as a handle ("chris_corry") is searched as words (K-818).
  if (field === "person_id") value = value.replace(/_/g, " ");

  if (field === "bill_id") {
    const found = (await widenEmptySearch("search_bills", { query: value, ...(state ? { state } : {}), limit: 10 }, (a) => search("search_bills", a))) as {
      bills?: { bill_id: string; identifier: string; state: string; session: string; title: string }[];
    };
    const bills = found?.bills ?? [];
    // Results come newest action first, so the first exact number is the current one.
    const exact = bills.filter((b) => squash(b.identifier) === squash(value));
    const states = new Set(exact.map((b) => b.state));
    const pick = exact.length && states.size === 1 ? exact[0] : !exact.length && bills.length === 1 ? bills[0] : null;
    if (pick) return { kind: "ok", args: { ...args, bill_id: pick.bill_id } };
    const list = (exact.length ? exact : bills).slice(0, 5).map((b) => ({
      bill_id: b.bill_id, identifier: b.identifier, state: b.state, session: b.session, title: b.title,
    }));
    return list.length ? { kind: "choose", field, query: value, candidates: list } : { kind: "none", field, query: value };
  }

  const found = (await widenEmptySearch("search_people", { query: value, ...(state ? { state } : {}), limit: 10 }, (a) => search("search_people", a))) as {
    people?: { person_id: string; name: string; [k: string]: unknown }[];
  };
  const people = found?.people ?? [];
  const exact = people.filter((p) => squash(p.name) === squash(value));
  const pick = exact.length === 1 ? exact[0] : !exact.length && people.length === 1 ? people[0] : null;
  if (pick) return { kind: "ok", args: { ...args, person_id: pick.person_id } };
  const list = (exact.length ? exact : people).slice(0, 5).map(({ person_id, name, party, state: st, chamber, district }) => ({
    person_id, name, party, state: st, chamber, district,
  }));
  return list.length ? { kind: "choose", field, query: value, candidates: list } : { kind: "none", field, query: value };
}

// K-806: "What bills are on my lists?" on the on-device model called get_list with a list's name
// (or none) instead of calling list_workspaces first. A list tool's list and workspace are looked
// up here: a list name, or the reader's only list, runs in one call; otherwise the reader's lists
// come back to choose from, with their bill counts.
const LIST_TOOLS = new Set(["get_list", "recent_events"]);
const LIST_KEYS = ["list", "list_name", "name", "workspace_name"];

type ListRow = { workspace: string; workspace_name: string; list_id: string; name: string; client: string | null; bills: number };

const ORDINALS = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"];
/** The 0-based place a list was asked for by ("1", "#2", "list 3", "first", "my second list"), or null. */
export function listOrdinal(asked: string): number | null {
  const text = asked.trim().toLowerCase().replace(/^(my|the)\s+/, "").replace(/\s+list$/, "").replace(/^list\s*/, "").replace(/^#/, "");
  if (/^\d{1,2}$/.test(text)) return Number(text) >= 1 ? Number(text) - 1 : null;
  const word = ORDINALS.indexOf(text);
  return word >= 0 ? word : null;
}

export async function resolveList(tool: string, input: Record<string, unknown>, search: Search): Promise<Resolved> {
  if (!LIST_TOOLS.has(tool)) return { kind: "ok", args: input };
  const args = { ...input };
  const text = (k: string) => (typeof args[k] === "string" ? String(args[k]).trim() : "");
  // K-815: a model with no list in mind fills the slot anyway ("unknown", "all"); that is no list.
  const PLACEHOLDER = /^(unknown|all|any|none|null|undefined|n\/a|\*|my lists?|all lists|every list)$/i;
  const asked = [text("list_id"), text("list"), text("list_name"), text("name")].find((v) => v && !PLACEHOLDER.test(v)) ?? "";
  const workspaceAsked = text("workspace") || text("workspace_name");
  for (const k of LIST_KEYS) delete args[k];
  if (PLACEHOLDER.test(text("list_id"))) delete args.list_id;
  const listIsId = UUID.test(asked);
  // recent_events needs no list; with a real id and a workspace, nothing to look up.
  if (listIsId && text("workspace")) return { kind: "ok", args: { ...args, list_id: asked } };
  if (tool === "recent_events" && !asked && text("workspace")) return { kind: "ok", args };

  const found = (await search("list_workspaces", {})) as {
    workspaces?: { workspace: string; name: string; lists?: { list_id: string; name: string; client: string | null; bills: number }[] }[];
  };
  const spaces = found?.workspaces ?? [];
  const lower = workspaceAsked.toLowerCase();
  const inSpace = spaces.filter((w) => !lower || w.workspace.toLowerCase() === lower || w.name.toLowerCase() === lower);
  const rows: ListRow[] = (inSpace.length ? inSpace : spaces).flatMap((w) =>
    (w.lists ?? []).map((l) => ({ workspace: w.workspace, workspace_name: w.name, ...l })));
  const workspaceOf = (row: ListRow) => ({ workspace: row.workspace });

  if (tool === "recent_events" && !asked) {
    const one = inSpace.length === 1 ? inSpace[0] : spaces.length === 1 ? spaces[0] : null;
    if (one) return { kind: "ok", args: { ...args, workspace: one.workspace } };
    return spaces.length
      ? { kind: "choose", field: "workspace", query: workspaceAsked || "your workspaces", candidates: spaces.map((w) => ({ workspace: w.workspace, name: w.name })) }
      : { kind: "none", field: "workspace", query: workspaceAsked || "your workspaces" };
  }
  const key = squash(asked);
  const exact = listIsId ? rows.filter((r) => r.list_id === asked.toLowerCase()) : rows.filter((r) => key && squash(r.name) === key);
  const partial = !exact.length && key && !listIsId ? rows.filter((r) => squash(r.name).includes(key)) : [];
  const matches = exact.length ? exact : partial;
  // K-826: "my first list" reached get_list as list "1" and was asked to choose from one list. A
  // number or an ordinal word with no list of that name is the list at that place.
  const ordinal = !matches.length && !listIsId ? listOrdinal(asked) : null;
  const pick = matches.length === 1
    ? matches[0]
    : ordinal !== null && ordinal < rows.length
      ? rows[ordinal]
      : !asked && rows.length === 1 ? rows[0] : null;
  if (pick) return { kind: "ok", args: { ...args, ...workspaceOf(pick), list_id: pick.list_id } };
  const list = (matches.length ? matches : rows).slice(0, 20);
  return list.length
    ? { kind: "choose", field: "list_id", query: asked || "your lists", candidates: list }
    : { kind: "none", field: "list_id", query: asked || "your lists" };
}

// K-807: "What has the Washington House Finance committee heard recently?" had no way to a
// committee's id: there is no committee search tool. A committee named in place of its id is
// looked up by name (and state, and House or Senate), like a bill or a person (K-803).
const COMMITTEE_TOOLS = new Set(["get_committee", "get_hearings"]);
const COMMITTEE_KEYS = ["committee", "committee_name", "name", "query"];

export async function resolveCommittee(tool: string, input: Record<string, unknown>, search: Search): Promise<Resolved> {
  if (!COMMITTEE_TOOLS.has(tool)) return { kind: "ok", args: input };
  const args = { ...input };
  const text = (k: string) => (typeof args[k] === "string" ? String(args[k]).trim() : "");
  let asked = [text("committee_id"), ...COMMITTEE_KEYS.map(text)].find(Boolean) ?? "";
  for (const k of COMMITTEE_KEYS) delete args[k];
  // K-818: a committee_id with no letters ("0000…") is a placeholder, not a committee.
  if (!/[a-z]/i.test(asked)) { asked = ""; delete args.committee_id; }
  if (!asked) return { kind: "ok", args };
  if (UUID.test(asked)) return { kind: "ok", args: { ...args, committee_id: asked } };
  // get_committee takes no state; get_hearings keeps its own state filter.
  let state = typeof args.state === "string" ? stateCode(args.state) ?? undefined : undefined;
  if (tool === "get_committee") delete args.state;
  const words = asked.split(/\s+/);
  for (let n = Math.min(3, words.length - 1); n >= 1; n--) {
    const code = stateCode(words.slice(0, n).join(" "));
    if (code && code !== "us" || code === "us" && /^(us|u\.s\.|congress)$/i.test(words[0]!)) { state ??= code!; asked = words.slice(n).join(" "); break; }
  }
  type Row = { committee_id: string; name: string; chamber: string | null; state: string; active: boolean };
  const find = async (query: string) =>
    ((await search("find_committees", { query, ...(state ? { state } : {}) })) as { committees?: Row[] })?.committees ?? [];
  let rows = await find(asked);
  // "House Finance": committee names rarely carry the chamber, so a miss tries the name alone (K-818).
  const bare = asked.replace(/^(house|senate|assembly)\s+/i, "");
  if (!rows.length && bare !== asked && bare) { asked = bare; rows = await find(bare); }
  const live = rows.filter((r) => r.active);
  const pick = rows.length === 1 ? rows[0] : live.length === 1 ? live[0] : null;
  if (pick) return { kind: "ok", args: { ...args, committee_id: pick.committee_id } };
  return rows.length
    ? { kind: "choose", field: "committee_id", query: asked, candidates: rows.slice(0, 8) }
    : { kind: "none", field: "committee_id", query: asked };
}

// K-818: find_bills and count_bills take a sponsor's person_id, and compare_votes a second one in
// compare_with. Live, the model sent "Chris Corry" and "New York" there. A name is looked up; one
// person is used, and anything else is dropped from the call and noted.
const PERSON_FILTERS: Record<string, readonly string[]> = {
  // compare_votes is listed for its session as well (K-819).
  find_bills: ["sponsor"],
  count_bills: ["sponsor"],
  compare_votes: ["compare_with"],
};

export async function resolvePersonFilters(
  tool: string,
  input: Record<string, unknown>,
  search: Search,
): Promise<{ args: Record<string, unknown>; ignored: string[] }> {
  const keys = PERSON_FILTERS[tool];
  if (!keys) return { args: input, ignored: [] };
  const args = { ...input };
  const ignored: string[] = [];
  for (const key of keys) {
    const raw = args[key];
    if (typeof raw !== "string" || !raw.trim() || UUID.test(raw.trim())) continue;
    const value = raw.trim().replace(/_/g, " ");
    const state = typeof args.state === "string" ? stateCode(args.state) ?? undefined : undefined;
    const found = stateCode(value) ? null : ((await widenEmptySearch("search_people", { query: value, ...(state ? { state } : {}), limit: 10 }, (a) => search("search_people", a))) as {
      people?: { person_id: string; name: string }[];
    });
    const people = found?.people ?? [];
    const exact = people.filter((p) => squash(p.name) === squash(value));
    const pick = exact.length === 1 ? exact[0] : !exact.length && people.length === 1 ? people[0] : null;
    if (pick) { args[key] = pick.person_id; continue; }
    delete args[key];
    ignored.push(`${key}=${JSON.stringify(raw)}`);
  }
  // K-819: compare_votes needs a session, and the model sent "current". A session that is not an
  // id becomes the first person's latest session, the one get_person_votes reads by default.
  if (tool === "compare_votes" && typeof args.person_id === "string" && UUID.test(args.person_id)) {
    const given = typeof args.session === "string" ? args.session.trim() : "";
    if (!UUID.test(given)) {
      const read = (await search("get_person_votes", { person_id: args.person_id, limit: 1 })) as {
        session?: { id?: string } | string | null;
        sessions?: { id?: string }[];
      } | null;
      const latest = typeof read?.session === "string" ? read.session : read?.session?.id ?? read?.sessions?.[0]?.id;
      if (latest && UUID.test(latest)) {
        args.session = latest;
        if (given) ignored.push(`session=${JSON.stringify(given)}`);
      }
    }
  }
  return { args, ignored };
}
