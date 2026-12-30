// The K-244 allies and opponents panel (decision 0321). Rows are written here as the superuser,
// standing in for the insights job. Checks: rows merge across clients by organization, a client
// guest sees only their client's rows and bills, every count links to its bills, and a row with
// fewer than 20 bills lists its bills instead of a percentage.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { billsBehind, figureHref, insights, type AllyRow } from "@/lib/data/insights";
import { addClient } from "@/lib/data/members";
import { addBills, createList } from "@/lib/data/lists";
import { Agreement, AlliesPanel } from "@/components/InsightAllies";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k244-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let c1: string;
let c2: string;
const ORG = "0190a000-0000-7000-8000-000000000244";
const ORG2 = "0190a000-0000-7000-8000-000000000245";
const COUNTED = "2027-02-20T18:40:00+00:00";

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Odile");
  guest = await makeUser(t, "Gale");
  const wsId = await makeWorkspace(owner.id, slug, "Allies firm");
  const [b1, b2, b3] = core.bills.map((b) => b.id) as [string, string, string];
  await inWorkspace(owner.id, slug, async (tx) => {
    c1 = await addClient(tx, "Tenants Union");
    c2 = await addClient(tx, "Water District");
    await addBills(tx, await createList(tx, "Tenants bills", c1), core.jurisdictionId, "HB 1, HB 2");
    await addBills(tx, await createList(tx, "Water bills", c2), core.jurisdictionId, "HB 3");
  });
  await addMember(guest.id, wsId, "guest", c1);
  const holders: [string, AllyRow[]][] = [
    [c1, [
      { org_id: ORG, name: "Rivers Council", same_bill_ids: [b1], other_bill_ids: [b2], identifier_by_bill: { [b1]: "WA HB 1", [b2]: "WA HB 2" } },
      { org_id: ORG2, name: "Ports Alliance", same_bill_ids: [b1], other_bill_ids: [], identifier_by_bill: { [b1]: "WA HB 1" } },
    ]],
    [c2, [{ org_id: ORG, name: "Rivers Council", same_bill_ids: [b3], other_bill_ids: [], identifier_by_bill: { [b3]: "WA HB 3" } }]],
  ]; // prettier-ignore
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where id = $1", [wsId]);
    for (const [client, rows] of holders) {
      await c.query(
        `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
         values ($1, $2, 'allies', $3::jsonb, $4::jsonb, $5)`,
        [wsId, client, JSON.stringify(rows), JSON.stringify([{ adapter: "wa_csi", as_of: COUNTED }]), COUNTED],
      );
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

describe("allies and opponents", () => {
  it("merges clients by organization and links every count to its bills", async () => {
    const [b1, b2, b3] = core.bills.map((b) => b.id);
    const view = await inWorkspace(owner.id, slug, (tx) => insights(tx));
    expect(view.allies.map((a) => a.name)).toEqual(["Rivers Council", "Ports Alliance"]);
    expect(billsBehind(view, { panel: "allies", org: ORG, agree: "same" }).sort()).toEqual([b1, b3].sort());
    expect(billsBehind(view, { panel: "allies", org: ORG, agree: "other" })).toEqual([b2]);
    const html = renderToStaticMarkup(<AlliesPanel view={view} ctx={{ slug, client: null, j: null }} />);
    expect(html).toContain(
      figureHref(slug, { panel: "allies", org: ORG, agree: "other", client: null, j: null }).replace(/&/g, "&amp;"),
    );
    expect(html).toContain("data-agreement-bills");
    // The update time shows once in the page head; the panel keeps its source line (K-600, W12).
    expect(html).not.toContain("Updated");
    expect(html).toContain('<p class="source">');
  });

  it("cuts a client guest to their client's rows and bills", async () => {
    const [b1, b2] = core.bills.map((b) => b.id);
    const view = await inWorkspace(guest.id, slug, (tx) => insights(tx));
    const rivers = view.allies.find((a) => a.org_id === ORG);
    expect(rivers?.same_bill_ids).toEqual([b1]);
    expect(rivers?.other_bill_ids).toEqual([b2]);
    expect(Object.keys(rivers?.identifier_by_bill ?? {}).sort()).toEqual([b1, b2].sort());
  });

  it("shows a percentage only with 20 or more bills behind a row", () => {
    const ids = (n: number, p: string) => Array.from({ length: n }, (_, i) => `${p}${i}`);
    const big: AllyRow = { org_id: ORG, name: "Big", same_bill_ids: ids(15, "s"), other_bill_ids: ids(5, "o"), identifier_by_bill: {} };
    expect(renderToStaticMarkup(<Agreement row={big} />)).toContain("75% same side");
    const small: AllyRow = { ...big, same_bill_ids: ids(2, "s"), other_bill_ids: [], identifier_by_bill: { s0: "WA HB 1", s1: "WA HB 2" } };
    const html = renderToStaticMarkup(<Agreement row={small} />);
    expect(html).not.toContain("%");
    expect(html).toContain("Same side: WA HB 1, WA HB 2");
  });
});
