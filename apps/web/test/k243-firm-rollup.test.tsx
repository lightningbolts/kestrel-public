// K-243 the firm roll-up and "Mark filed" (decision 0320). Checks: owners and admins mark any
// lobbyist's month, an editor only their own (in app code and in row-level security), a viewer and
// a client guest never; every mark and unmark is audited; the roll-up counts entries, totals by
// section, unreviewed suggestions (positions and notes, not hearings), and flags an unfiled month
// past the 15th as overdue.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace } from "@/lib/db";
import { addClient } from "@/lib/data/members";
import { addEntry, LobbyError } from "@/lib/data/lobbying";
import { filingOf, filingStatus, firmRollup, markFiled, unmarkFiled } from "@/lib/data/lobbyFirm";
import { periodOf } from "@/lib/lobbying/l2";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
}));

const t = tag();
const slug = `k243-${t}`;
const teamSlug = `k243team-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let guest: { id: string };
let wsId: string;
let tenant: string;
const FEB = periodOf("2027-02")!;
const MAR = periodOf("2027-03")!;
const TODAY = "2027-03-20";

async function sql<T extends object = object>(text: string, values: unknown[] = []): Promise<T[]> {
  const c = await admin();
  try {
    return (await c.query<T>(text, values)).rows;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Dana");
  editor = await makeUser(t, "Eli");
  viewer = await makeUser(t, "Vera");
  guest = await makeUser(t, "Gus");
  wsId = await makeWorkspace(owner.id, slug, "Reyes Public Affairs");
  await makeWorkspace(owner.id, teamSlug, "Team plan firm");
  await sql("update app.workspaces set plan = 'firm' where slug = $1", [slug]);
  await sql("update app.workspaces set plan = 'team' where slug = $1", [teamSlug]);
  await inWorkspace(owner.id, slug, async (tx) => {
    tenant = await addClient(tx, "Tenant Union");
  });
  await addMember(editor.id, wsId, "editor");
  await addMember(viewer.id, wsId, "viewer");
  await addMember(guest.id, wsId, "guest", tenant);

  const [hb1, hb2] = core.bills.map((b) => b.id);
  await inWorkspace(owner.id, slug, async (tx) => {
    await addEntry(tx, { activityOn: "2027-02-01", lobbyistId: owner.id, clientId: tenant, expenseKind: "compensation", amountCents: 500000 });
    await addEntry(tx, { activityOn: "2027-02-10", lobbyistId: owner.id, clientId: tenant, expenseKind: "entertainment", amountCents: 8450, description: "Lunch" });
    await addEntry(tx, { activityOn: "2027-02-11", lobbyistId: owner.id, clientId: tenant, expenseKind: "entertainment", amountCents: 1550, description: "Coffee" });
    await addEntry(tx, { activityOn: "2027-02-12", lobbyistId: owner.id, clientId: tenant, subject: "Rent stabilization" });
    await addEntry(tx, { activityOn: "2027-02-06", lobbyistId: editor.id, clientId: tenant, contact: "Rep. Ortiz", bill: "HB 2", jurisdictionId: core.jurisdictionId });
    // Outside February: not counted.
    await addEntry(tx, { activityOn: "2027-03-01", lobbyistId: owner.id, clientId: tenant, expenseKind: "compensation", amountCents: 500000 });
  }); // prettier-ignore
  // The owner set a position on HB 1 on Feb 3 (no log entry that day: one unreviewed line). The
  // editor set one on HB 2 on Feb 6 and logged a contact that day, so it is reviewed.
  await sql(
    `insert into app.positions (workspace_id, bill_id, client_id, grade, tags, set_by, set_at) values
     ($1, $2, $3, 'support', '{}', $4, '2027-02-03T18:00:00Z'),
     ($1, $5, null, 'oppose', '{}', $6, '2027-02-06T18:00:00Z')`,
    [wsId, hb1, tenant, owner.id, hb2, editor.id],
  );
  // A note at 07:30 UTC on Feb 5 is 11:30 PM Pacific on Feb 4: a second unreviewed line.
  await sql(
    `insert into app.notes (workspace_id, bill_id, author_id, body, created_at)
     values ($1, $2, $3, 'Called the sponsor''s office', '2027-02-05T07:30:00Z')`,
    [wsId, hb2, owner.id],
  );
});

afterAll(async () => {
  await cleanup(t);
});

describe("mark filed", () => {
  it("lets an owner mark and unmark anyone's month, and audits both", async () => {
    await inWorkspace(owner.id, slug, (tx) => markFiled(tx, FEB, editor.id, "2027-03-12", TODAY));
    const filing = await inWorkspace(owner.id, slug, (tx) => filingOf(tx, FEB, editor.id));
    expect(filing?.filedOn).toBe("2027-03-12");
    expect(filing?.markedByName).toBe(`Dana ${t}`);
    // Marking again replaces the day.
    await inWorkspace(owner.id, slug, (tx) => markFiled(tx, FEB, editor.id, "2027-03-14", TODAY));
    expect((await inWorkspace(owner.id, slug, (tx) => filingOf(tx, FEB, editor.id)))?.filedOn).toBe("2027-03-14");
    expect(await inWorkspace(owner.id, slug, (tx) => unmarkFiled(tx, FEB, editor.id))).toBe(true);
    expect(await inWorkspace(owner.id, slug, (tx) => unmarkFiled(tx, FEB, editor.id))).toBe(false);
    const audit = await sql<{ action: string; before: unknown; after: unknown }>(
      `select action, before, after from app.audit_log
        where workspace_id = $1 and target_type = 'lobby_filing' order by id`,
      [wsId],
    );
    expect(audit.map((a) => a.action)).toEqual(["lobby_filing.marked", "lobby_filing.marked", "lobby_filing.unmarked"]);
    expect(audit[1]?.before).toEqual({ period: "2027-02", filedOn: "2027-03-12" });
    expect(audit[2]?.before).toEqual({ period: "2027-02", filedOn: "2027-03-14" });
  });

  it("lets an editor mark only their own month", async () => {
    await inWorkspace(editor.id, slug, (tx) => markFiled(tx, FEB, editor.id, "2027-03-10", TODAY));
    await expect(inWorkspace(editor.id, slug, (tx) => markFiled(tx, FEB, owner.id, "2027-03-10", TODAY))).rejects.toThrow(
      LobbyError,
    );
    // Row-level security says the same without the app check.
    await expect(
      inWorkspace(editor.id, slug, (tx) =>
        tx.client.query(
          `insert into app.lobby_filings (workspace_id, lobbyist_id, period, filed_on, marked_by)
           values ($1, $2, '2027-02-01', '2027-03-10', $3)`,
          [wsId, owner.id, editor.id],
        ),
      ),
    ).rejects.toThrow(/row-level security/);
    await expect(
      inWorkspace(editor.id, slug, (tx) =>
        tx.client.query("delete from app.lobby_filings where workspace_id = $1 and lobbyist_id <> $2 returning 1", [wsId, editor.id]),
      ),
    ).resolves.toMatchObject({ rowCount: 0 });
    await inWorkspace(editor.id, slug, (tx) => unmarkFiled(tx, FEB, editor.id));
  });

  it("refuses viewers, client guests, other plans, and bad days", async () => {
    await expect(inWorkspace(viewer.id, slug, (tx) => markFiled(tx, FEB, viewer.id, "2027-03-10", TODAY))).rejects.toThrow(LobbyError);
    await expect(inWorkspace(guest.id, slug, (tx) => markFiled(tx, FEB, guest.id, "2027-03-10", TODAY))).rejects.toThrow(LobbyError);
    await expect(inWorkspace(owner.id, teamSlug, (tx) => markFiled(tx, FEB, owner.id, "2027-03-10", TODAY))).rejects.toThrow(
      /Firm plan/,
    );
    await expect(inWorkspace(owner.id, slug, (tx) => markFiled(tx, FEB, owner.id, "2027-03-21", TODAY))).rejects.toThrow(/future/);
    await expect(inWorkspace(owner.id, slug, (tx) => markFiled(tx, FEB, owner.id, "2027-01-31", TODAY))).rejects.toThrow(/before/);
    await expect(inWorkspace(owner.id, slug, (tx) => markFiled(tx, FEB, guest.id, "2027-03-10", TODAY))).rejects.toThrow(
      /Pick a lobbyist/,
    );
    // A client guest reads no filings at all.
    await inWorkspace(owner.id, slug, (tx) => markFiled(tx, FEB, owner.id, "2027-03-10", TODAY));
    const seen = await inWorkspace(guest.id, slug, (tx) => tx.client.query("select 1 from app.lobby_filings"));
    expect(seen.rowCount).toBe(0);
    await inWorkspace(owner.id, slug, (tx) => unmarkFiled(tx, FEB, owner.id));
  });
});

describe("firm roll-up", () => {
  it("counts each lobbyist's month and flags the overdue ones", async () => {
    await inWorkspace(owner.id, slug, (tx) => markFiled(tx, FEB, owner.id, "2027-03-15", TODAY));
    const rows = await inWorkspace(owner.id, slug, (tx) => firmRollup(tx, FEB, TODAY));
    const dana = rows.find((r) => r.userId === owner.id)!;
    const eli = rows.find((r) => r.userId === editor.id)!;
    expect(rows.map((r) => r.name).sort()).toEqual([`Dana ${t}`, `Eli ${t}`, `Vera ${t}`]);
    expect(dana.entries).toBe(4);
    expect(dana.totals).toEqual([
      { kind: "compensation", amountCents: 500000 },
      { kind: "entertainment", amountCents: 10000 },
    ]);
    expect(dana.unreviewed).toBe(2);
    expect(dana.status).toBe("filed");
    expect(eli.entries).toBe(1);
    expect(eli.totals).toEqual([]);
    expect(eli.unreviewed).toBe(0);
    expect(eli.status).toBe("overdue");
    await inWorkspace(owner.id, slug, (tx) => unmarkFiled(tx, FEB, owner.id));
  });

  it("is for owners and admins on the Firm plan only", async () => {
    await expect(inWorkspace(editor.id, slug, (tx) => firmRollup(tx, FEB, TODAY))).rejects.toThrow(LobbyError);
    await expect(inWorkspace(guest.id, slug, (tx) => firmRollup(tx, FEB, TODAY))).rejects.toThrow(LobbyError);
    await expect(inWorkspace(owner.id, teamSlug, (tx) => firmRollup(tx, FEB, TODAY))).rejects.toThrow(/Firm plan/);
  });

  it("says where a month stands", () => {
    const filed = { filedOn: "2027-03-10", markedByName: "Dana", markedAt: "" };
    expect(filingStatus(FEB, filed, "2027-04-01")).toBe("filed");
    expect(filingStatus(FEB, null, "2027-02-20")).toBe("open");
    expect(filingStatus(FEB, null, "2027-03-15")).toBe("due");
    expect(filingStatus(FEB, null, "2027-03-16")).toBe("overdue");
    expect(filingStatus(MAR, null, TODAY)).toBe("open");
  });

  it("renders the page with a Mark filed form for an overdue row and no form for a guest", async () => {
    const { default: Page } = await import("@/app/w/[ws]/lobbying/firm/page");
    session.userId = owner.id;
    const html = renderToStaticMarkup(await Page({ params: Promise.resolve({ ws: slug }), searchParams: Promise.resolve({ period: "2026-01" }) }));
    expect(html).toContain("data-rollup");
    expect(html).toContain('data-status="overdue"');
    expect(html).toContain("data-mark-filed");
    expect(html).toContain("Source:");
    session.userId = editor.id;
    const asEditor = renderToStaticMarkup(await Page({ params: Promise.resolve({ ws: slug }), searchParams: Promise.resolve({}) }));
    expect(asEditor).not.toContain("data-rollup");
    expect(asEditor).toContain("owners and admins");
  });
});
