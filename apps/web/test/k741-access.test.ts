// K-741: assistantAccess returns the same tier and guest flag as the two calls it replaces, for a
// public user, an Advocate, a member of Team and Firm workspaces, a guest-only user, and a member
// who is also a guest elsewhere. One read-only transaction and one query must not change the answer.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { assistantAccess, assistantGuest, assistantTier } from "@/lib/assistant/tools";
import { admin, addMember, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";

type U = { id: string; email: string };

const t = tag();
let db: Client;
let publicUser: U;
let advocateUser: U;
let teamFirmUser: U;
let guestUser: U;
let mixedUser: U;
let boss: U;

async function plan(slug: string, value: "advocate" | "team" | "firm"): Promise<void> {
  await db.query("update app.workspaces set plan = $1 where slug = $2", [value, slug]);
}

async function guestClient(workspaceId: string): Promise<string> {
  const { rows } = await db.query<{ id: string }>(
    "insert into app.clients (workspace_id, name) values ($1, $2) returning id",
    [workspaceId, `Guest client ${t}`],
  );
  return rows[0]!.id;
}

beforeAll(async () => {
  const users = (await Promise.all(
    ["Public", "Advocate", "TeamFirm", "Guest", "Mixed", "Boss"].map((n) => makeUser(t, n)),
  )) as U[];
  [publicUser, advocateUser, teamFirmUser, guestUser, mixedUser, boss] = [
    users[0]!,
    users[1]!,
    users[2]!,
    users[3]!,
    users[4]!,
    users[5]!,
  ];
  db = await admin();

  const advocate = `advocate-${t}`;
  await makeWorkspace(advocateUser.id, advocate, "Advocate firm");
  await plan(advocate, "advocate");

  const team = `team-${t}`;
  const firm = `firm-${t}`;
  await makeWorkspace(teamFirmUser.id, team, "Team firm");
  await makeWorkspace(teamFirmUser.id, firm, "Firm firm");
  await plan(team, "team");
  await plan(firm, "firm");

  const guestWs = `guest-${t}`;
  const guestWsId = await makeWorkspace(boss.id, guestWs, "Guest host");
  await plan(guestWs, "firm");
  await addMember(guestUser.id, guestWsId, "guest", await guestClient(guestWsId));

  const mixedTeam = `mixed-team-${t}`;
  const mixedGuestWs = `mixed-guest-${t}`;
  const mixedGuestId = await makeWorkspace(boss.id, mixedGuestWs, "Mixed guest host");
  await makeWorkspace(mixedUser.id, mixedTeam, "Mixed team");
  await plan(mixedTeam, "team");
  await plan(mixedGuestWs, "firm");
  await addMember(mixedUser.id, mixedGuestId, "guest", await guestClient(mixedGuestId));
});

afterAll(async () => {
  await db.query("delete from app.ai_threads where user_id = any($1::uuid[])", [
    [publicUser.id, advocateUser.id, teamFirmUser.id, guestUser.id, mixedUser.id, boss.id],
  ]);
  await db.end();
  await cleanup(t);
});

describe("assistantAccess and the two calls it replaces", () => {
  it("returns the same tier and guest flag for each kind of account", async () => {
    const cases: { name: string; user: U; tier: string; guest: boolean }[] = [
      { name: "public", user: publicUser, tier: "public", guest: false },
      { name: "advocate", user: advocateUser, tier: "advocate", guest: false },
      { name: "team and firm member", user: teamFirmUser, tier: "firm", guest: false },
      { name: "guest only", user: guestUser, tier: "public", guest: true },
      { name: "member and guest elsewhere", user: mixedUser, tier: "team", guest: true },
    ];
    for (const c of cases) {
      const access = await assistantAccess(c.user.id);
      const tier = await assistantTier(c.user.id);
      const guest = await assistantGuest(c.user.id);
      expect(access, c.name).toEqual({ tier, guest });
      expect(access, c.name).toEqual({ tier: c.tier, guest: c.guest });
    }
  });

  it("still exports the two older calls unchanged", async () => {
    expect(await assistantTier(teamFirmUser.id)).toBe("firm");
    expect(await assistantGuest(guestUser.id)).toBe(true);
    expect(await assistantGuest(teamFirmUser.id)).toBe(false);
  });
});
