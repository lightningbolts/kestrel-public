// K-598 (audit 2026-12-06, finding 32): a bill whose title matches ranks above one that only
// matched in its subject text, then the latest action decides. Reads run through the public
// connection, as /api/search does.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { withPublic } from "@/lib/data/public";
import { searchAll } from "@/lib/data/search";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let adminDb: Client;
let web: Client;
let olderTitle: string;
let newerTitle: string;
let subjectOnly: string;

beforeAll(async () => {
  core = await makeCore(t);
  adminDb = await admin();
  // Three bills: two with the word in the title (the newer first), one with it only in the subject
  // text and the newest action of all.
  olderTitle = core.bills[0]!.id;
  newerTitle = core.bills[1]!.id;
  subjectOnly = core.bills[2]!.id;
  await adminDb.query(
    `update core.bills set title = $2, last_action_on = $3 where id = $1`,
    [olderTitle, "Climate resilience grants", "2027-01-01"],
  );
  await adminDb.query(
    `update core.bills set title = $2, last_action_on = $3 where id = $1`,
    [newerTitle, "Climate bonds", "2027-02-01"],
  );
  await adminDb.query(
    `update core.bills set title = $2, subjects = array['climate'], last_action_on = $3 where id = $1`,
    [subjectOnly, "Agriculture appropriations", "2027-03-01"],
  );
  web = await webClient();
});

afterAll(async () => {
  await adminDb?.end();
  await web?.end();
  await cleanup(t);
});

describe("bill search ranking", () => {
  it("puts title matches first, newest action first inside them, then subject-only matches", async () => {
    const groups = await withPublic((client) => searchAll(client, "climate"));
    const bills = groups.find((g) => g.kind === "bills")?.items ?? [];
    expect(bills.map((b) => b.id).slice(0, 3)).toEqual([newerTitle, olderTitle, subjectOnly]);
  });
});
