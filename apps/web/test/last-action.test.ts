// A bill's last action is the newest one on or before its last-action date (UI test 2026-11-25,
// F-11). The Washington feed lists a scheduled hearing as an action dated ahead, and the normalizer
// keeps last_action_on at the newest action on or before the jurisdiction's own date (K-90). The
// fixture's HB 1 has last_action_on Feb 20, 2027 and a stored action dated Feb 22.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { billRows } from "@/lib/data/bills";
import { listBills, recentActions } from "@/lib/data/public";
import { addBills, createList } from "@/lib/data/lists";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";

const t = tag();
const slug = `la-${t}`;
let core: Core;
let owner: { id: string };
let web: Client;
const passed = "Third reading, passed; yeas, 57; nays, 40.";

beforeAll(async () => {
  core = await makeCore(t);
  // The bills list reads legislatures only; the fixture's jurisdiction is a city.
  const c = await admin();
  try {
    await c.query("update core.jurisdictions set kind = 'district' where id = $1", [core.jurisdictionId]);
  } finally {
    await c.end();
  }
  owner = await makeUser(t, "Lee");
  await makeWorkspace(owner.id, slug, "Last action firm");
  await inWorkspace(owner.id, slug, async (tx) => {
    const list = await createList(tx, "Housing", null);
    await addBills(tx, list, core.jurisdictionId, "HB 1");
  });
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
  await cleanup(t);
});

describe("last action", () => {
  it("pairs the bills list's date with the action on that date, not a later one", async () => {
    const rows = await listBills(web, { abbrs: [`t${t}`] });
    const hb1 = rows.find((r) => r.id === core.bills[0]!.id);
    expect(hb1).toBeDefined();
    expect(hb1?.lastAction).toBe(passed);
  });

  it("does the same on a workspace list", async () => {
    const rows = await inWorkspace(owner.id, slug, (tx) => billRows(tx));
    expect(rows.find((r) => r.billId === core.bills[0]!.id)?.lastAction).toBe(passed);
  });

  it("leaves an action dated after today out of recent actions", async () => {
    const rows = await recentActions(web, `t${t}`, { today: "2027-02-21", days: 30 });
    expect(rows.filter((r) => r.billId === core.bills[0]!.id).map((r) => r.description)).toEqual([
      passed,
      "Executive action taken; do pass.",
    ]);
  });
});
