// K-63 lobbying report helper (spec section 18 B2): entries through the web app's own data layer,
// the Firm plan and role gates, the client guest boundary, the page (with the line that says the
// user files the report), and the CSV export of a month of entries.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { addClient } from "@/lib/data/members";
import { addEntry, listEntries, LobbyError, lobbyists, parseAmount, removeEntry } from "@/lib/data/lobbying";
import { FILES_LINE, periodOf } from "@/lib/lobbying/l2";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
}));

const t = tag();
const slug = `lobby-${t}`;
const teamSlug = `lobbyteam-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let guest: { id: string };
let wsId: string;
let tenant: string;
let ports: string;
let teamClient: string;
const FEB = periodOf("2027-02")!;

async function setPlan(s: string, plan: string): Promise<void> {
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = $1 where slug = $2", [plan, s]);
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Dana Reyes");
  editor = await makeUser(t, "Eli");
  viewer = await makeUser(t, "Vera");
  guest = await makeUser(t, "Gus");
  wsId = await makeWorkspace(owner.id, slug, "Reyes Public Affairs");
  await makeWorkspace(owner.id, teamSlug, "Team plan firm");
  await setPlan(slug, "firm");
  await setPlan(teamSlug, "team");
  await inWorkspace(owner.id, slug, async (tx) => {
    tenant = await addClient(tx, "Tenant Union");
    ports = await addClient(tx, "Ports Alliance");
  });
  await inWorkspace(owner.id, teamSlug, async (tx) => {
    teamClient = await addClient(tx, "Team client");
  });
  await addMember(editor.id, wsId, "editor");
  await addMember(viewer.id, wsId, "viewer");
  await addMember(guest.id, wsId, "guest", tenant);

  // A month of entries for the owner, plus one in January and one in March.
  const j = core.jurisdictionId;
  await inWorkspace(owner.id, slug, async (tx) => {
    const me = owner.id;
    const add = (e: Omit<Parameters<typeof addEntry>[1], "lobbyistId">) => addEntry(tx, { lobbyistId: me, ...e });
    await add({ activityOn: "2027-02-02", clientId: tenant, contact: "Rep. Alvarez", bill: "HB 1", jurisdictionId: j });
    await add({ activityOn: "2027-02-09", clientId: tenant, contact: "House Housing Committee", bill: "HB 1", jurisdictionId: j, subject: "Notice period" });
    await add({ activityOn: "2027-02-10", clientId: tenant, contact: "Department of Commerce", subject: "Draft rule on rental registries" });
    await add({ activityOn: "2027-02-11", clientId: ports, contact: "Sen. Okafor", bill: "HB 2", jurisdictionId: j });
    await add({ activityOn: "2027-02-01", clientId: tenant, expenseKind: "compensation", amountCents: 500000 });
    await add({ activityOn: "2027-02-04", clientId: null, expenseKind: "personal", amountCents: 1200, description: "Parking" });
    await add({ activityOn: "2027-02-05", clientId: tenant, expenseKind: "entertainment", amountCents: 6000, description: "Coffee" });
    await add({
      activityOn: "2027-02-12",
      clientId: tenant,
      expenseKind: "entertainment",
      amountCents: 18450,
      description: "Dinner",
      place: "Ramblin' Jack's, Olympia",
      attendees: "Rep. Alvarez ($61.50), Rep. Chen ($61.50)",
    });
    await add({ activityOn: "2027-02-20", clientId: ports, expenseKind: "direct", amountCents: 120000, description: "Printing, Capitol Print Co." });
    await add({ activityOn: "2027-01-31", clientId: tenant, expenseKind: "compensation", amountCents: 999900 });
    await add({ activityOn: "2027-03-01", clientId: tenant, contact: "Rep. Alvarez", bill: "HB 3", jurisdictionId: j });
  });
  // The editor's own entry: never on the owner's report.
  await inWorkspace(editor.id, slug, (tx) =>
    addEntry(tx, { activityOn: "2027-02-03", lobbyistId: editor.id, clientId: tenant, contact: "Rep. Chen", bill: "HB 3", jurisdictionId: j }),
  );
});

afterAll(async () => {
  await cleanup(t);
});

describe("the log", () => {
  it("lists one lobbyist's month, with bills resolved", async () => {
    const rows = await inWorkspace(owner.id, slug, (tx) => listEntries(tx, FEB, owner.id), { readOnly: true });
    expect(rows).toHaveLength(9);
    expect(rows[0]).toMatchObject({ activityOn: "2027-02-01", clientName: "Tenant Union", expenseKind: "compensation", amountCents: 500000 });
    const hb1 = rows.find((r) => r.contact === "Rep. Alvarez")!;
    expect(hb1).toMatchObject({ billIdentifier: "HB 1", billTitle: "Concerning tenant protections", billId: core.bills[0]!.id });
    expect(rows.find((r) => r.description === "Parking")!.clientName).toBeNull();
  });

  it("lists the lobbyists, never a client guest", async () => {
    const names = await inWorkspace(owner.id, slug, async (tx) => (await lobbyists(tx)).map((l) => l.userId));
    expect(new Set(names)).toEqual(new Set([owner.id, editor.id, viewer.id]));
  });

  it("writes each addition and removal to the audit log", async () => {
    const id = await inWorkspace(owner.id, slug, (tx) =>
      addEntry(tx, { activityOn: "2027-02-27", lobbyistId: owner.id, clientId: tenant, subject: "Gone soon" }),
    );
    expect(await inWorkspace(owner.id, slug, (tx) => removeEntry(tx, id))).toBe(true);
    const c = await admin();
    try {
      const r = await c.query<{ action: string }>(
        "select action from app.audit_log where target_type = 'lobby_activity' and target_id = $1 order by at",
        [id],
      );
      expect(r.rows.map((x) => x.action)).toEqual(["lobby_activity.added", "lobby_activity.removed"]);
    } finally {
      await c.end();
    }
  });

  it("checks each entry before it is stored", async () => {
    const tryAdd = (e: Partial<Parameters<typeof addEntry>[1]>) =>
      inWorkspace(owner.id, slug, (tx) =>
        addEntry(tx, { activityOn: "2027-02-15", lobbyistId: owner.id, clientId: tenant, subject: "x", ...e }),
      );
    await expect(tryAdd({ activityOn: "2027-02-30" })).rejects.toThrow(/YYYY-MM-DD/);
    await expect(tryAdd({ subject: "", bill: "" })).rejects.toThrow(/a bill, a subject, or an expense/);
    await expect(tryAdd({ bill: "HB 999", jurisdictionId: core.jurisdictionId })).rejects.toThrow(/No matching bill found: HB 999/);
    await expect(tryAdd({ expenseKind: "direct", amountCents: null })).rejects.toThrow(/amount in dollars/);
    await expect(tryAdd({ amountCents: 500 })).rejects.toThrow(/expense type/);
    await expect(tryAdd({ clientId: null, expenseKind: "direct", amountCents: 500 })).rejects.toThrow(/own funds/);
    await expect(tryAdd({ clientId: teamClient })).rejects.toThrow(/client from the list/);
    await expect(tryAdd({ lobbyistId: guest.id })).rejects.toThrow(/lobbyist from the list/);
    expect([parseAmount("$1,200"), parseAmount("184.5"), parseAmount(""), parseAmount("12.345")]).toEqual([120000, 18450, null, Number.NaN]);
  });
});

describe("plan and role gates", () => {
  it("lets a viewer read but not write", async () => {
    const rows = await inWorkspace(viewer.id, slug, (tx) => listEntries(tx, FEB, owner.id));
    expect(rows).toHaveLength(9);
    await expect(
      inWorkspace(viewer.id, slug, (tx) => addEntry(tx, { activityOn: "2027-02-15", lobbyistId: viewer.id, clientId: tenant, subject: "x" })),
    ).rejects.toBeInstanceOf(LobbyError);
    // Row-level security says no too, around the app code.
    await expect(
      asUser(viewer.id, (_db, client) =>
        client.query(
          `insert into app.lobby_activity (workspace_id, lobbyist_id, client_id, activity_on, subject, created_by)
           values ($1, $2, $3, '2027-02-15', 'sneak', $2)`,
          [wsId, viewer.id, tenant],
        ),
      ),
    ).rejects.toThrow(/row-level security/);
  });

  it("keeps a client guest out of every row, even their own client's", async () => {
    const seen = await asUser(guest.id, async (_db, client) =>
      (await client.query("select 1 from app.lobby_activity where workspace_id = $1", [wsId])).rowCount,
    );
    expect(seen).toBe(0);
    await expect(inWorkspace(guest.id, slug, (tx) => listEntries(tx, FEB, owner.id))).rejects.toBeInstanceOf(LobbyError);
  });

  it("never shows one user's rows to the next request on a pooled connection", async () => {
    const outsider = await makeUser(t, "Otto");
    const shared = await webClient();
    try {
      const first = await inWorkspace(owner.id, slug, (tx) => listEntries(tx, FEB, owner.id), { client: shared });
      expect(first.length).toBeGreaterThan(0);
      const second = await asUser(
        outsider.id,
        async (_db, client) => (await client.query("select 1 from app.lobby_activity")).rowCount,
        { client: shared },
      );
      expect(second).toBe(0);
    } finally {
      await shared.end();
    }
  });

  it("adds entries only on the Firm plan", async () => {
    await expect(
      inWorkspace(owner.id, teamSlug, (tx) =>
        addEntry(tx, { activityOn: "2027-02-15", lobbyistId: owner.id, clientId: teamClient, subject: "x" }),
      ),
    ).rejects.toThrow(/Firm plan/);
  });
});

describe("the page and the export", () => {
  it("says the user files the report, and fills the L-2 fields for the month", async () => {
    const { default: LobbyingPage } = await import("@/app/w/[ws]/lobbying/page");
    session.userId = owner.id;
    const html = renderToStaticMarkup(
      await LobbyingPage({ params: Promise.resolve({ ws: slug }), searchParams: Promise.resolve({ period: "2027-02" }) }),
    );
    expect(FILES_LINE).toMatch(/^This page builds Washington's Public Disclosure Commission L-2 monthly report/);
    expect(FILES_LINE).toContain("Kestrel never files for you");
    expect(html).toContain(FILES_LINE.replace(/'/g, "&#x27;"));
    expect(html).toContain("Report for February 2027");
    expect(html).toContain("Due Mar 15, 2027");
    expect(html).toContain("Entertainment Expenses");
    expect(html).toContain("Non-itemized entertainment ($100 or less per occasion)");
    expect(html).toContain(`href="/w/${slug}/bills/${core.bills[0]!.id}"`);
    expect(html).toContain("Export CSV");
    expect(html).toContain("Add entry");
  });

  it("tells a client guest the log is not theirs", async () => {
    const { default: LobbyingPage } = await import("@/app/w/[ws]/lobbying/page");
    session.userId = guest.id;
    const html = renderToStaticMarkup(
      await LobbyingPage({ params: Promise.resolve({ ws: slug }), searchParams: Promise.resolve({ period: "2027-02" }) }),
    );
    expect(html).not.toContain("Tenant Union");
    expect(html).toContain("not client guests");
  });

  it("exports the month's L-2 rows as CSV", async () => {
    const { GET } = await import("@/app/w/[ws]/lobbying/export/route");
    session.userId = owner.id;
    const res = await GET(new Request(`http://x/w/${slug}/lobbying/export?period=2027-02&lobbyist=${owner.id}`), {
      params: Promise.resolve({ ws: slug }),
    });
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("text/csv; charset=utf-8");
    expect(res.headers.get("content-disposition")).toBe(`attachment; filename="L-2-2027-02-${slug}.csv"`);
    const name = `Dana Reyes ${t}`;
    const lines = (await res.text()).trimEnd().split("\r\n");
    expect(lines.slice(1)).toEqual([
      `2027-02,${name},Compensation,Tenant Union,,,,,Compensation earned this month,,,5000.00,No`,
      `2027-02,${name},Personal expenses,Own funds,,,,,"Personal expenses for travel, food and refreshments",,,12.00,No`,
      `2027-02,${name},Entertainment Expenses,Tenant Union,2027-02-12,,,,Dinner,"Ramblin' Jack's, Olympia","Rep. Alvarez ($61.50), Rep. Chen ($61.50)",184.50,Yes`,
      `2027-02,${name},Entertainment Expenses,Tenant Union,,,,,Non-itemized entertainment ($100 or less per occasion),,,60.00,No`,
      `2027-02,${name},Direct lobbying,Ports Alliance,2027-02-20,,,,"Printing, Capitol Print Co.",,,1200.00,Yes`,
      `2027-02,${name},Lobbying activity,Ports Alliance,,HB 2,Concerning water rights,Sen. Okafor,,,,,`,
      `2027-02,${name},Lobbying activity,Tenant Union,,HB 1,Concerning tenant protections; Notice period,Rep. Alvarez; House Housing Committee,,,,,`,
      `2027-02,${name},Lobbying activity,Tenant Union,,,Draft rule on rental registries,Department of Commerce,,,,,`,
    ]);
  });

  it("answers a guest's export with a 404 and a signed-out one with a 401", async () => {
    const { GET } = await import("@/app/w/[ws]/lobbying/export/route");
    const ask = () =>
      GET(new Request(`http://x/w/${slug}/lobbying/export?period=2027-02`), { params: Promise.resolve({ ws: slug }) });
    session.userId = guest.id;
    expect((await ask()).status).toBe(404);
    session.userId = null;
    expect((await ask()).status).toBe(401);
  });
});
