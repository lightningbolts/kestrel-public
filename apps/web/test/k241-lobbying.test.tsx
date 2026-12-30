// K-241 lobbying log follow-ups (decision 0317): suggested activity from the lobbyist's own
// positions, notes, and hearings on tracked bills; carry-forward of last month's compensation and
// personal expenses; the "Log a contact" link that fills Add an entry; and the page's new order.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace } from "@/lib/db";
import { addClient } from "@/lib/data/members";
import { addEntry, carryForward, listEntries, LobbyError, sameDayIn, suggestions } from "@/lib/data/lobbying";
import { periodOf, shiftPeriod } from "@/lib/lobbying/l2";
import { logHref, readPrefill } from "@/lib/lobbying/prefill";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
}));

const t = tag();
const slug = `lobsug-${t}`;
const teamSlug = `lobsugteam-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let guest: { id: string };
let wsId: string;
let tenant: string;
const FEB = periodOf("2027-02")!;
const JAN = shiftPeriod(FEB, -1);
const TODAY = "2027-02-28";

async function sql(text: string, values: unknown[] = []): Promise<void> {
  const c = await admin();
  try {
    await c.query(text, values);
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

  const [hb1, hb2, hb3] = core.bills.map((b) => b.id);
  // The owner set a position on HB 1 for Tenant Union on Feb 3, an editor set one on HB 2, and
  // HB 3 is only monitored, so its hearing suggests nothing.
  await sql(
    `insert into app.positions (workspace_id, bill_id, client_id, grade, tags, set_by, set_at) values
     ($1, $2, $3, 'support', '{}', $4, '2027-02-03T18:00:00Z'),
     ($1, $5, null, 'oppose', '{}', $6, '2027-02-06T18:00:00Z'),
     ($1, $7, null, 'monitor', '{}', $4, '2027-01-20T18:00:00Z')`,
    [wsId, hb1, tenant, owner.id, hb2, editor.id, hb3],
  );
  // A note at 07:30 UTC on Feb 5 is 11:30 PM Pacific on Feb 4.
  await sql(
    `insert into app.notes (workspace_id, bill_id, author_id, body, created_at)
     values ($1, $2, $3, 'Called the sponsor''s office', '2027-02-05T07:30:00Z')`,
    [wsId, hb2, owner.id],
  );
  const session = await admin();
  try {
    const s = await session.query<{ id: string }>("select session_id as id from core.bills where id = $1", [hb1]);
    const h = await session.query<{ id: string }>(
      `insert into core.hearings (jurisdiction_id, session_id, chamber_id, starts_at, status, source_key, content_hash)
       values ($1, $2, $3, '2027-02-15T18:00:00Z', 'scheduled', $4, '\\x00'),
              ($1, $2, $3, '2027-02-16T18:00:00Z', 'scheduled', $5, '\\x00'),
              ($1, $2, $3, '2027-02-17T18:00:00Z', 'cancelled', $6, '\\x00') returning id`,
      [core.jurisdictionId, s.rows[0]!.id, core.lower, `lobsug-${t}-h1`, `lobsug-${t}-h2`, `lobsug-${t}-h3`],
    );
    const [h1, h2, h3] = h.rows.map((r) => r.id);
    await session.query(
      `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values
       ($1, 1, $4, 'public_hearing'), ($2, 1, $5, 'public_hearing'), ($3, 1, $4, 'public_hearing')`,
      [h1, h2, h3, hb1, hb3],
    );
  } finally {
    await session.end();
  }

  // January's recurring amounts, and an entertainment expense that does not repeat.
  await inWorkspace(owner.id, slug, async (tx) => {
    const add = (e: Omit<Parameters<typeof addEntry>[1], "lobbyistId">) => addEntry(tx, { lobbyistId: owner.id, ...e });
    await add({ activityOn: "2027-01-31", clientId: tenant, expenseKind: "compensation", amountCents: 500000 });
    await add({ activityOn: "2027-01-04", clientId: null, expenseKind: "personal", amountCents: 1200, description: "Parking" });
    await add({ activityOn: "2027-01-05", clientId: tenant, expenseKind: "entertainment", amountCents: 6000, description: "Coffee" });
  });
});

afterAll(async () => {
  await sql("delete from core.hearings where source_key like $1", [`lobsug-${t}-%`]);
  await cleanup(t);
});

describe("suggested activity", () => {
  it("lists the lobbyist's own positions and notes and the hearings on bills with a stance", async () => {
    const rows = await inWorkspace(owner.id, slug, (tx) => suggestions(tx, FEB, owner.id, TODAY), { readOnly: true });
    const hb1 = core.bills[0]!;
    const hb2 = core.bills[1]!;
    expect(rows.map((r) => [r.source, r.on, r.identifier])).toEqual([
      ["hearing", "2027-02-15", "HB 1"],
      ["note", "2027-02-04", "HB 2"],
      ["position", "2027-02-03", "HB 1"],
    ]);
    expect(rows[0]).toMatchObject({ billId: hb1.id, clientId: tenant, clientName: "Tenant Union", contact: "House of Representatives" });
    expect(rows[1]).toMatchObject({ billId: hb2.id, clientId: null });
    // The editor's position is theirs, not the owner's; HB 3 is only monitored; the cancelled
    // hearing on the 17th is left out.
    const ed = await inWorkspace(editor.id, slug, (tx) => suggestions(tx, FEB, editor.id, TODAY), { readOnly: true });
    expect(ed.map((r) => [r.source, r.on, r.identifier])).toEqual([
      ["hearing", "2027-02-15", "HB 1"],
      ["position", "2027-02-06", "HB 2"],
    ]);
  });

  it("leaves out a hearing that has not happened yet", async () => {
    const rows = await inWorkspace(owner.id, slug, (tx) => suggestions(tx, FEB, owner.id, "2027-02-10"), { readOnly: true });
    expect(rows.map((r) => r.source)).toEqual(["note", "position"]);
  });

  it("drops a suggestion once the log has an entry for that bill and day", async () => {
    await inWorkspace(owner.id, slug, (tx) =>
      addEntry(tx, {
        lobbyistId: owner.id,
        activityOn: "2027-02-15",
        clientId: tenant,
        contact: "House Housing Committee",
        bill: "HB 1",
        jurisdictionId: core.jurisdictionId,
      }),
    );
    const rows = await inWorkspace(owner.id, slug, (tx) => suggestions(tx, FEB, owner.id, TODAY), { readOnly: true });
    expect(rows.map((r) => r.source)).toEqual(["note", "position"]);
  });

  it("is closed to client guests", async () => {
    await expect(inWorkspace(guest.id, slug, (tx) => suggestions(tx, FEB, owner.id, TODAY))).rejects.toThrow(LobbyError);
  });
});

describe("carry forward", () => {
  it("puts a day on the same day of a shorter month, or its last day", () => {
    expect(sameDayIn("2027-01-31", FEB)).toBe("2027-02-28");
    expect(sameDayIn("2027-01-04", FEB)).toBe("2027-02-04");
    expect(sameDayIn("2028-01-30", periodOf("2028-02")!)).toBe("2028-02-29");
  });

  it("copies compensation and personal expenses only, once", async () => {
    const added = await inWorkspace(owner.id, slug, (tx) => carryForward(tx, FEB, JAN, owner.id));
    expect(added).toBe(2);
    const feb = await inWorkspace(owner.id, slug, (tx) => listEntries(tx, FEB, owner.id), { readOnly: true });
    const money = feb.filter((e) => e.expenseKind);
    expect(money.map((e) => [e.activityOn, e.expenseKind, e.amountCents])).toEqual([
      ["2027-02-04", "personal", 1200],
      ["2027-02-28", "compensation", 500000],
    ]);
    expect(money[0]).toMatchObject({ description: "Parking", clientName: null });
    expect(money[1]).toMatchObject({ clientName: "Tenant Union" });
    // Carrying again adds nothing.
    expect(await inWorkspace(owner.id, slug, (tx) => carryForward(tx, FEB, JAN, owner.id))).toBe(0);
  });

  it("adds each entry once when two requests carry at the same time", async () => {
    const MAR = shiftPeriod(FEB, 1);
    const [a, b] = await Promise.all([
      inWorkspace(owner.id, slug, (tx) => carryForward(tx, MAR, FEB, owner.id)),
      inWorkspace(owner.id, slug, (tx) => carryForward(tx, MAR, FEB, owner.id)),
    ]);
    expect(a + b).toBe(2);
    const mar = await inWorkspace(owner.id, slug, (tx) => listEntries(tx, MAR, owner.id), { readOnly: true });
    expect(mar.map((e) => [e.activityOn, e.expenseKind])).toEqual([
      ["2027-03-04", "personal"],
      ["2027-03-28", "compensation"],
    ]);
  });

  it("records each copy in the audit log", async () => {
    const c = await admin();
    try {
      const { rows } = await c.query<{ n: number }>(
        `select count(*)::int as n from app.audit_log
          where workspace_id = $1 and action = 'lobby_activity.added' and after ? 'carriedFrom'`,
        [wsId],
      );
      expect(rows[0]!.n).toBe(4);
    } finally {
      await c.end();
    }
  });

  it("needs an editor on the Firm plan", async () => {
    await expect(inWorkspace(viewer.id, slug, (tx) => carryForward(tx, FEB, JAN, viewer.id))).rejects.toThrow(LobbyError);
    await expect(inWorkspace(owner.id, teamSlug, (tx) => carryForward(tx, FEB, JAN, owner.id))).rejects.toThrow(
      "Firm plan",
    );
  });
});

describe("Log a contact", () => {
  it("builds a link that opens Add an entry with the fields filled", () => {
    const href = logHref("acme", { on: "2027-02-15", bill: "HB 1110", j: "wa", client: null, contact: "House Housing", subject: "Rent caps" });
    expect(href).toBe(
      "/w/acme/lobbying?period=2027-02&add=1&on=2027-02-15&bill=HB+1110&j=wa&contact=House+Housing&subject=Rent+caps#add-entry",
    );
    const u = new URL(href, "https://kestrel.test");
    expect(readPrefill((k) => u.searchParams.get(k) ?? undefined)).toEqual({
      open: true,
      on: "2027-02-15",
      bill: "HB 1110",
      j: "wa",
      client: undefined,
      contact: "House Housing",
      subject: "Rent caps",
    });
  });

  it("drops a malformed field instead of passing it to the form", () => {
    const bad: Record<string, string> = { on: "Feb 15", j: "WA1", client: "not-a-client", bill: "x".repeat(60), contact: "  " };
    const p = readPrefill((k) => bad[k]);
    expect(p).toMatchObject({ open: false, on: undefined, j: undefined, client: undefined, contact: undefined });
    expect(p.bill).toHaveLength(40);
  });

  it("shows on the bill page and the dashboard's hearings only when the user can log", () => {
    const bill = readFileSync(join(__dirname, "../app/w/[ws]/bills/[id]/page.tsx"), "utf8");
    expect(bill).toMatch(/\{canLog\(ws\) \? \(\s*<>[\s\S]*Log a contact/);
    const dash = readFileSync(join(__dirname, "../components/InsightAttention.tsx"), "utf8");
    expect(dash).toMatch(/ctx\.log && r\.day \? [\s\S]*data-log-contact/);
  });
});

describe("the page", () => {
  it("puts suggestions first, the form last, and opens the form from a link", async () => {
    session.userId = owner.id;
    const { default: LobbyingPage } = await import("@/app/w/[ws]/lobbying/page");
    const html = renderToStaticMarkup(
      await LobbyingPage({
        params: Promise.resolve({ ws: slug }),
        searchParams: Promise.resolve({
          period: "2027-02",
          add: "1",
          on: "2027-02-04",
          bill: "HB 2",
          client: tenant,
          contact: "Sen. Okafor",
        }),
      }),
    );
    const suggested = html.indexOf("Suggested activity");
    const report = html.indexOf("Report for February 2027");
    const form = html.indexOf('id="add-entry"');
    expect(suggested).toBeGreaterThan(-1);
    expect(suggested).toBeLessThan(report);
    expect(report).toBeLessThan(form);
    expect(html).toContain("You wrote a note");
    expect(html).toContain("Add to log");
    expect(html).toContain("Carry forward");
    expect(html).toMatch(/<details class="add-entry" open="">/);
    expect(html).toContain('value="Sen. Okafor"');
    expect(html).toContain('value="HB 2"');
    expect(html).toContain('value="2027-02-04"');
  });

  it("keeps the form closed and offers no Add to log for a viewer", async () => {
    session.userId = viewer.id;
    const { default: LobbyingPage } = await import("@/app/w/[ws]/lobbying/page");
    const html = renderToStaticMarkup(
      await LobbyingPage({
        params: Promise.resolve({ ws: slug }),
        searchParams: Promise.resolve({ period: "2027-02", lobbyist: owner.id }),
      }),
    );
    expect(html).not.toContain("Add to log");
    expect(html).not.toContain('class="add-entry" open');
  });
});
