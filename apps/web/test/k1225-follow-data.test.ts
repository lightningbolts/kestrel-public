// K-1225 (decision 0993), as kestrel_web under row-level security: where a reader follows many things
// at once, what the Follow menu reads, and an organization that files for itself in many legislatures.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { withPublic } from "@/lib/data/public";
import { searchLobbying } from "@/lib/data/lobbyingPublic";
import { followKey, followPanel, followPlacesOn } from "@/lib/data/followPanel";
import { followPerson } from "@/lib/data/follows";
import { followTarget } from "@/lib/data/ruleFollows";
import { withReader } from "@/lib/data/searchReader";
import { trackBill } from "@/lib/data/track";
import { createList } from "@/lib/data/lists";
import type { SearchItem } from "@/lib/search";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const [one, two, theirs] = [`k1225a-${t}`, `k1225b-${t}`, `k1225c-${t}`];
const WORD = `Quillmark${t.replace(/[^a-z0-9]/gi, "")}`;
let core: Core;
let owner: string;
let viewer: string;
let stranger: string;
let person: string;
let org: string;
let firmOrg: string;

async function sql<R extends Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}
const id = async (text: string, params: unknown[] = []) => (await sql<{ id: string }>(text, params))[0]!.id;
const PLACES = ["wa", "tx", "ca", "or", "co", "oh", "us"];

beforeAll(async () => {
  core = await makeCore(t);
  [owner, viewer, stranger] = [(await makeUser(t, "Owner")).id, (await makeUser(t, "Viewer")).id, (await makeUser(t, "Stranger")).id];
  const ws = await makeWorkspace(owner, one, "Alpha");
  await makeWorkspace(owner, two, "Beta");
  await makeWorkspace(stranger, theirs, "Theirs");
  await addMember(viewer, ws, "viewer");
  person = await id("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [`Ada ${t}`]);
  org = await id("insert into core.orgs (name, normalized_name) values ($1, $2) returning id", [`${WORD} Corporation`, WORD.toLowerCase()]);
  firmOrg = await id("insert into core.orgs (name, normalized_name) values ($1, $2) returning id", [`Harbor Health ${t}`, `harbor health ${t}`]);
  await sql(
    `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count)
     select $1, $2, array_agg(id), '2026-01-01', '2026-06-30', 7, 0 from core.jurisdictions where abbr = any($3::text[])`,
    [org, `${WORD} Corporation`, PLACES],
  );
  const filer = async (abbr: string, name: string, clients: number, only: string) => {
    const key = `${abbr}-${t}-${name.length}`;
    await sql(
      `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills)
       select $1, id, $2, '2026-01-01', '2026-06-30', 1, 0, '[]' from core.jurisdictions where abbr = $3`,
      [key, name, abbr],
    );
    await sql(
      `insert into core.lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end, name, clients, reports, bills, client_list)
       select $1, id, '2026-01-01', '2026-06-30', $2, $4, 1, 0, $5::jsonb from core.jurisdictions where abbr = $3`,
      [key, name, abbr, clients, JSON.stringify([{ orgId: only }])],
    );
  };
  for (const abbr of PLACES) await filer(abbr, `${WORD} Corp.`, 1, org);
  await filer("wa", `${WORD} Strategies Group`, 40, firmOrg);
});

afterAll(async () => {
  await sql("delete from core.lobby_filer_periods where filer_key like $1", [`%-${t}-%`]);
  await sql("delete from core.lobby_filer_summaries where filer_key like $1", [`%-${t}-%`]);
  await sql("delete from core.lobby_org_summaries where org_id = $1", [org]);
  await cleanup(t);
  await sql("delete from core.orgs where id = any($1::uuid[])", [[org, firmOrg]]);
  await sql("delete from core.people where id = $1", [person]);
});

describe("an organization that files for itself in every legislature", () => {
  it("is one result, and a firm with other clients keeps its own", async () => {
    const rows = await withPublic((client) => searchLobbying(client, WORD.toLowerCase(), 5));
    expect(rows.map((r) => [r.kind, r.name])).toEqual([
      ["org", `${WORD} Corporation`],
      ["filer", `${WORD} Strategies Group`],
    ]);
    expect(rows[0]!.context).toMatch(/7|Washington/);
  });
});

describe("where a reader follows things", () => {
  const refs = () => [{ kind: "person" as const, target: person }, { kind: "org" as const, target: org }];
  const places = (user: string) => asUser(user, (_db, c) => followPlacesOn(c, user, refs()), { readOnly: true });

  it("reads people and organizations together, for each of the reader's own workspaces", async () => {
    await inWorkspace(owner, one, (tx) => followPerson(tx, person));
    await inWorkspace(owner, two, (tx) => followTarget(tx, { kind: "org", target: org }));
    await inWorkspace(stranger, theirs, (tx) => followTarget(tx, { kind: "org", target: org }));
    const mine = await places(owner);
    const on = (user: Awaited<ReturnType<typeof places>>, i: number) => user.get(followKey(refs()[i]!))!.map((p) => [p.slug, p.canEdit, p.following]);
    expect(on(mine, 0)).toEqual([[one, true, true], [two, true, false]]);
    expect(on(mine, 1)).toEqual([[one, true, false], [two, true, true]]);
    expect(on(await places(viewer), 0)).toEqual([[one, false, true]]);
    expect(on(await places(viewer), 1)).toEqual([[one, false, false]]);
  });

  it("opens the menu with the names and the reader's own alert where it is followed", async () => {
    const panel = await followPanel(owner, { kind: "org", target: org });
    expect(panel.places.map((p) => [p.name, p.following, p.alert?.on ?? null])).toEqual([["Alpha", false, null], ["Beta", true, true]]);
  });

  it("puts Track and Follow state on search results, with no workspace or list name", async () => {
    await inWorkspace(owner, one, async (tx) => trackBill(tx, await createList(tx, "Private list", null), core.bills[0]!.id));
    const items: SearchItem[] = [
      { kind: "bills", id: core.bills[0]!.id, href: "/b", title: "Bill", context: "" },
      { kind: "legislators", id: person, href: "/p", title: "Ada", context: "", follow: { kind: "person", target: person } },
      { kind: "hearings", id: "h", href: "/h", title: "Hearing", context: "" },
    ];
    await withReader(owner, items);
    expect(items[0]!.tracks!.find((w) => w.slug === one)!.lists.map((l) => l.tracked)).toEqual([true]);
    expect(items[1]!.places!.map((p) => p.following)).toEqual([true, false]);
    expect(items[2]).toEqual({ kind: "hearings", id: "h", href: "/h", title: "Hearing", context: "" });
    expect(JSON.stringify(items)).not.toMatch(/Private list|Alpha|Beta/);
  });
});
