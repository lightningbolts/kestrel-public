// K-87 plan gates (F-34; decision 0123): the Free and Advocate plans offer no invitations, the
// Team plan holds 10 people and the Firm plan 50 (decision 0856) counting open invitations, and no plan but Firm offers clients or
// client guests (spec section 11).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { canInvite, hasClients, seatLimit, SEAT_LIMITS } from "@/lib/billing/plans";
import { checkClientsAllowed, checkInviteLimit, checkResendLimit, CLIENTS_PLAN_NOTE, INVITE_PLAN_NOTE, LimitReached } from "@/lib/data/limits";
import { admin, cleanup, inWorkspace, makeUser, makeWorkspace, tag } from "./fixtures";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

const t = tag();
const slugs = { free: `free-${t}`, advocate: `adv-${t}`, team: `team-${t}`, firm: `firm-${t}` };
let owner: { id: string };

async function setPlan(slug: string, plan: string): Promise<void> {
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = $1 where slug = $2", [plan, slug]);
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  owner = await makeUser(t, "Paula");
  for (const [plan, slug] of Object.entries(slugs)) {
    await makeWorkspace(owner.id, slug, `${plan} plan test`);
    await setPlan(slug, plan === "free" ? "public" : plan);
  }
}, 30_000);

afterAll(async () => cleanup(t), 30_000);

describe("plan rules (spec section 11)", () => {
  it("gives the Free and Advocate plans one seat, the Team plan 10, and the Firm plan 50", () => {
    expect(SEAT_LIMITS).toEqual({ public: 1, advocate: 1, team: 10, firm: 50 });
    expect(["public", "advocate", "team", "firm"].map((p) => canInvite(p as never))).toEqual([false, false, true, true]);
  });

  it("keeps clients to the Firm plan", () => {
    expect(["public", "advocate", "team", "firm"].map((p) => hasClients(p as never))).toEqual([false, false, false, true]);
  });
});

describe("invitation and client checks", () => {
  it("refuses invitations on the Free and Advocate plans", async () => {
    for (const slug of [slugs.free, slugs.advocate]) {
      await expect(inWorkspace(owner.id, slug, (tx) => checkInviteLimit(tx, "viewer", 1))).rejects.toThrow(
        INVITE_PLAN_NOTE,
      );
    }
  });

  it("refuses a client guest outside the Firm plan", async () => {
    await expect(inWorkspace(owner.id, slugs.team, (tx) => checkInviteLimit(tx, "guest", 1))).rejects.toThrow(
      CLIENTS_PLAN_NOTE,
    );
    await expect(inWorkspace(owner.id, slugs.firm, (tx) => checkInviteLimit(tx, "guest", 1))).resolves.toBeUndefined();
  });

  it("holds the Team plan to 10 people, counting open invitations", async () => {
    // The owner is one seat, so nine more fit and ten do not.
    await expect(inWorkspace(owner.id, slugs.team, (tx) => checkInviteLimit(tx, "editor", 9))).resolves.toBeUndefined();
    await expect(inWorkspace(owner.id, slugs.team, (tx) => checkInviteLimit(tx, "editor", 10))).rejects.toThrow(
      /Not enough seats on the Team plan: 1 of 10 used/,
    );
    const c = await admin();
    try {
      await c.query(
        `insert into app.invitations (workspace_id, email, role, token_hash, invited_by)
         select w.id, 'open-' || n || '-${t}@k09.test', 'viewer', sha256(('${t}' || n)::bytea), $1
           from app.workspaces w, generate_series(1, 9) n where w.slug = $2`,
        [owner.id, slugs.team],
      );
    } finally {
      await c.end();
    }
    await expect(inWorkspace(owner.id, slugs.team, (tx) => checkInviteLimit(tx, "editor", 1))).rejects.toThrow(
      /10 of 10 used/,
    );
  });

  it("holds the Firm plan to 50 people, or to the seats a larger agreement bills for (decision 0856)", async () => {
    await expect(inWorkspace(owner.id, slugs.firm, (tx) => checkInviteLimit(tx, "editor", 49))).resolves.toBeUndefined();
    await expect(inWorkspace(owner.id, slugs.firm, (tx) => checkInviteLimit(tx, "editor", 50))).rejects.toThrow(
      /1 of 50 used.*talk to us about more seats/,
    );
    expect([seatLimit("firm", null), seatLimit("firm", 1), seatLimit("firm", 120), seatLimit("team", 120)]).toEqual([50, 50, 120, 10]);
    const c = await admin();
    try {
      await c.query(
        `insert into app.billing (workspace_id, stripe_customer_id, status, seats)
         select id, 'cus_${t}', 'active', 120 from app.workspaces where slug = $1`,
        [slugs.firm],
      );
      await expect(inWorkspace(owner.id, slugs.firm, (tx) => checkInviteLimit(tx, "editor", 119))).resolves.toBeUndefined();
      await expect(inWorkspace(owner.id, slugs.firm, (tx) => checkInviteLimit(tx, "editor", 120))).rejects.toThrow(/1 of 120 used/);
    } finally {
      await c.query("delete from app.billing where stripe_customer_id = $1", [`cus_${t}`]);
      await c.end();
    }
  });

  it("needs a free seat to resend an expired invitation, but not an open one", async () => {
    // The Team workspace is at 10 of 10 from the test above: the owner and nine open invitations.
    const c = await admin();
    let expired: string;
    let open: string;
    try {
      expired = (
        await c.query<{ id: string }>(
          `insert into app.invitations (workspace_id, email, role, token_hash, invited_by, expires_at)
           select w.id, 'expired-${t}@k09.test', 'viewer', sha256('expired-${t}'::bytea), $1, now() - interval '1 day'
             from app.workspaces w where w.slug = $2 returning id`,
          [owner.id, slugs.team],
        )
      ).rows[0]!.id;
      open = (
        await c.query<{ id: string }>(
          "select i.id from app.invitations i join app.workspaces w on w.id = i.workspace_id where w.slug = $1 and i.expires_at > now() limit 1",
          [slugs.team],
        )
      ).rows[0]!.id;
    } finally {
      await c.end();
    }
    await expect(inWorkspace(owner.id, slugs.team, (tx) => checkResendLimit(tx, expired))).rejects.toThrow(/10 of 10 used/);
    await expect(inWorkspace(owner.id, slugs.team, (tx) => checkResendLimit(tx, open))).resolves.toBeUndefined();
    expect(read("lib/actions/workspace.ts")).toMatch(/await checkResendLimit\(tx, text\(form, "id"\)\);\s*await resendInvitation\(/);
  });

  it("offers clients on the Firm plan only", async () => {
    await expect(inWorkspace(owner.id, slugs.team, async (tx) => checkClientsAllowed(tx))).rejects.toBeInstanceOf(
      LimitReached,
    );
    await expect(inWorkspace(owner.id, slugs.firm, async (tx) => checkClientsAllowed(tx))).resolves.toBeUndefined();
  });

  it("runs the checks in the invite and add-client actions", () => {
    const src = read("lib/actions/workspace.ts");
    expect(src).toMatch(/checkInviteLimit\(tx, text\(form, "role"\), splitAddresses\(addresses\)\.length\);\s*return invite\(/);
    expect(src).toMatch(/checkClientsAllowed\(tx\);\s*await addClient\(/);
  });

  it("shows the settings page's form only where the plan allows it", () => {
    const src = read("app/w/[ws]/settings/page.tsx");
    expect(src).toContain("canInvite(ws.plan) ?");
    expect(src).toContain("{INVITE_PLAN_NOTE}");
    expect(src).toContain("allowGuest={hasClients(ws.plan)}");
    // The client form moved to its own settings tab (K-600, W22), behind the same gate.
    expect(read("app/w/[ws]/settings/clients/page.tsx")).toContain("hasClients(ws.plan) ?");
  });
});
