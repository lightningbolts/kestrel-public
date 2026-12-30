// K-1098: a legislator's node in a traced path carries the party the bill's map draws them in.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { findConnectionPath } from "@/lib/data/connections";
import { admin, tag, webClient } from "./fixtures";
import { seedPath, type PathSeed } from "./k1098-seed";

let root: Client;
let web: Client;
let ids: PathSeed;

beforeAll(async () => {
  root = await admin();
  web = await webClient();
  ids = await seedPath(root, tag());
});

afterAll(async () => {
  await web?.end();
  await root?.end();
});

describe("a path's legislator", () => {
  it.each([
    ["stored with a seat", "stored", "dem"],
    ["known only from their casts", "castOnly", "rep"],
    ["with no party on record", "noParty", "ind"],
  ] as const)("%s", async (_, who, party) => {
    await web.query("begin");
    const path = await findConnectionPath(web, { kind: "person", id: ids[who] }, { kind: "bill", id: ids.bill });
    await web.query("rollback");
    expect(path!.found).toBe(true);
    expect(path!.from.party).toBe(party);
    expect(path!.graph.nodes.find((n) => n.kind === "person")!.party).toBe(party);
  });
});
