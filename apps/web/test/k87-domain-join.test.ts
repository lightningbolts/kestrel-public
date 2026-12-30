// K-87 domain joining (F-35; decision 0129): an owner or admin opens a Team or Firm workspace to
// the domain of their own verified email, and a signed-in user whose verified email is at that
// domain joins as a viewer without an invitation, inside the plan's seats: 10 on Team, 50 on Firm
// or the larger number the workspace is billed for (decision 0856).
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser } from "@/lib/db";
import { SEAT_LIMITS } from "@/lib/billing/plans";
import { LimitReached } from "@/lib/data/limits";
import {
  DOMAIN_COPY,
  disableDomainJoining,
  domainJoining,
  domainOf,
  enableBlocker,
  enableDomainJoining,
  fill,
  isPublicMailDomain,
  joinableWorkspaces,
  joinByDomain,
  JoinRefused,
} from "@/lib/data/domains";
import { addMember, admin, cleanup, inWorkspace, makeUser, makeWorkspace, tag } from "./fixtures";

const t = tag();
const slugs = { team: `dteam-${t}`, firm: `dfirm-${t}`, free: `dfree-${t}`, full: `dfull-${t}` };
const ids: Record<keyof typeof slugs, string> = { team: "", firm: "", free: "", full: "" };
type User = { id: string; email: string };
let owner: User, editor: User, outsider: User, second: User;

async function sql<R extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  owner = await makeUser(t, "Dora");
  editor = await makeUser(t, "Eli");
  outsider = await makeUser(t, "Omar");
  second = await makeUser(t, "Sana");
  for (const [k, slug] of Object.entries(slugs) as [keyof typeof slugs, string][]) {
    ids[k] = await makeWorkspace(owner.id, slug, `${k} domain test`);
    await sql("update app.workspaces set plan = $1 where id = $2", [k === "free" ? "public" : k === "firm" ? "firm" : "team", ids[k]]);
  }
  await addMember(editor.id, ids.team, "editor");
}, 30_000);

afterAll(async () => cleanup(t), 30_000);

describe("turning domain joining on and off", () => {
  it("refuses public mail services, an unverified email, and the Free plan", () => {
    expect(isPublicMailDomain("gmail.com")).toBe(true);
    expect(isPublicMailDomain("Outlook.com")).toBe(true);
    expect(isPublicMailDomain("k09.test")).toBe(false);
    expect(enableBlocker("team", "dora@gmail.com")).toBe(fill(DOMAIN_COPY.publicDomain, { domain: "gmail.com" }));
    expect(enableBlocker("team", null)).toBe(DOMAIN_COPY.unverified);
    expect(enableBlocker("public", owner.email)).toBe(DOMAIN_COPY.plan);
    expect(enableBlocker("advocate", owner.email)).toBe(DOMAIN_COPY.plan);
    expect(enableBlocker("firm", owner.email)).toBeNull();
  });

  it("writes nothing for a public domain or on the Free plan", async () => {
    await expect(inWorkspace(owner.id, slugs.team, (tx) => enableDomainJoining(tx, "dora@gmail.com"))).rejects.toThrow(
      LimitReached,
    );
    await expect(inWorkspace(owner.id, slugs.free, (tx) => enableDomainJoining(tx, owner.email))).rejects.toThrow(
      DOMAIN_COPY.plan,
    );
    expect(await sql("select 1 from app.workspace_domains where workspace_id = any($1)", [[ids.team, ids.free]])).toHaveLength(0);
  });

  it("lets only owners and admins turn it on, and row-level security agrees", async () => {
    await expect(inWorkspace(editor.id, slugs.team, (tx) => enableDomainJoining(tx, editor.email))).rejects.toThrow(
      /role does not allow/,
    );
    // Past the app check, the domains_manage policy refuses the insert too.
    await expect(
      asUser(editor.id, (_db, c) =>
        c.query("insert into app.workspace_domains (workspace_id, domain, verified_at) values ($1, 'k09.test', now())", [ids.team]),
      ),
    ).rejects.toThrow(/row-level security/);
  });

  it("writes the owner's own domain as a viewer join, with an audit row", async () => {
    const domain = await inWorkspace(owner.id, slugs.team, (tx) => enableDomainJoining(tx, owner.email));
    expect(domain).toBe(domainOf(owner.email));
    const rows = await sql<{ domain: string; join_role: string; verified: boolean }>(
      "select domain::text, join_role, verified_at is not null as verified from app.workspace_domains where workspace_id = $1",
      [ids.team],
    );
    expect(rows).toEqual([{ domain: "k09.test", join_role: "viewer", verified: true }]);
    expect(await inWorkspace(owner.id, slugs.team, domainJoining)).toBe("k09.test");
    const audit = await sql<{ action: string; actor_id: string }>(
      "select action, actor_id from app.audit_log where workspace_id = $1 and action like 'domain.%'",
      [ids.team],
    );
    expect(audit).toEqual([{ action: "domain.enabled", actor_id: owner.id }]);
  });

  it("hides the domain row from a non-member and from a member who cannot manage", async () => {
    for (const who of [outsider, editor]) {
      const rows = await asUser(who.id, async (_db, c) =>
        (await c.query("select * from app.workspace_domains where workspace_id = $1", [ids.team])).rows,
      );
      expect(rows).toHaveLength(0);
    }
  });
});

describe("joining by domain", () => {
  it("lists the open workspace for a verified address at the domain, and nothing without one", async () => {
    const list = await joinableWorkspaces(outsider.id, outsider.email);
    expect(list.filter((w) => Object.values(ids).includes(w.id))).toEqual([
      { id: ids.team, name: "team domain test", slug: slugs.team },
    ]);
    expect(await joinableWorkspaces(outsider.id, null)).toEqual([]);
    // An address that is not the caller's own lists nothing.
    expect(await joinableWorkspaces(outsider.id, second.email)).toEqual([]);
  });

  it("refuses an unverified email and an address that is not the caller's", async () => {
    await expect(joinByDomain(outsider.id, ids.team, null)).rejects.toThrow(DOMAIN_COPY.notVerified);
    await expect(joinByDomain(outsider.id, ids.team, second.email)).rejects.toThrow(DOMAIN_COPY.notVerified);
  });

  it("refuses a workspace open to another domain, and one on the Free plan", async () => {
    await sql("insert into app.workspace_domains (workspace_id, domain, verified_at) values ($1, 'elsewhere.test', now())", [ids.firm]);
    await sql("insert into app.workspace_domains (workspace_id, domain, verified_at) values ($1, 'k09.test', now())", [ids.free]);
    for (const id of [ids.firm, ids.free]) {
      await expect(joinByDomain(outsider.id, id, outsider.email)).rejects.toThrow(DOMAIN_COPY.closed);
    }
    const listed = (await joinableWorkspaces(outsider.id, outsider.email)).map((w) => w.id);
    expect(listed).not.toContain(ids.firm);
    expect(listed).not.toContain(ids.free);
    await sql("delete from app.workspace_domains where workspace_id = any($1)", [[ids.firm, ids.free]]);
  });

  it("inserts only a viewer membership, even when the row says editor, and audits the join", async () => {
    await sql("update app.workspace_domains set join_role = 'editor' where workspace_id = $1", [ids.team]);
    const slug = await asUser(outsider.id, async (_db, c) => {
      const r = await c.query<{ slug: string }>("select app.join_by_domain($1, $2) as slug", [ids.team, outsider.email]);
      // The caller's id is put back for the rest of the transaction.
      const me = await c.query<{ id: string }>("select current_setting('app.user_id', true) as id");
      expect(me.rows[0]!.id).toBe(outsider.id);
      return r.rows[0]!.slug;
    });
    expect(slug).toBe(slugs.team);
    const m = await sql("select role, invited_by, client_id from app.memberships where user_id = $1 and workspace_id = $2", [
      outsider.id,
      ids.team,
    ]);
    expect(m).toEqual([{ role: "viewer", invited_by: null, client_id: null }]);
    const audit = await sql("select actor_id, action, target_id from app.audit_log where workspace_id = $1 and action = 'member.joined_by_domain'", [
      ids.team,
    ]);
    expect(audit).toEqual([{ actor_id: outsider.id, action: "member.joined_by_domain", target_id: outsider.id }]);
    // A member is not offered the workspace again.
    expect((await joinableWorkspaces(outsider.id, outsider.email)).map((w) => w.id)).not.toContain(ids.team);
  });

  it("refuses a full Team workspace, counting open invitations", async () => {
    // app.join_by_domain holds the Team limit in SQL; it must match the plan rules.
    expect(SEAT_LIMITS.team).toBe(10);
    await inWorkspace(owner.id, slugs.full, (tx) => enableDomainJoining(tx, owner.email));
    await sql(
      `insert into app.invitations (workspace_id, email, role, token_hash, invited_by)
       select $1, 'dopen-' || n || '-${t}@k09.test', 'viewer', sha256(('d${t}' || n)::bytea), $2
         from generate_series(1, 9) n`,
      [ids.full, owner.id],
    );
    await expect(joinByDomain(second.id, ids.full, second.email)).rejects.toThrow(
      DOMAIN_COPY.full,
    );
    expect(await sql("select 1 from app.memberships where user_id = $1 and workspace_id = $2", [second.id, ids.full])).toHaveLength(0);
    // One open invitation fewer leaves a seat.
    await sql("delete from app.invitations where workspace_id = $1 and email = $2", [ids.full, `dopen-1-${t}@k09.test`]);
    await expect(joinByDomain(second.id, ids.full, second.email)).resolves.toBe(slugs.full);
  });

  it("refuses a Firm workspace at 50 seats, unless it is billed for more", async () => {
    expect(SEAT_LIMITS.firm).toBe(50);
    await inWorkspace(owner.id, slugs.firm, (tx) => enableDomainJoining(tx, owner.email));
    await sql(
      `insert into app.invitations (workspace_id, email, role, token_hash, invited_by)
       select $1, 'fopen-' || n || '-${t}@k09.test', 'viewer', sha256(('f${t}' || n)::bytea), $2
         from generate_series(1, 49) n`,
      [ids.firm, owner.id],
    );
    await expect(joinByDomain(second.id, ids.firm, second.email)).rejects.toThrow(DOMAIN_COPY.full);
    await sql("insert into app.billing (workspace_id, stripe_customer_id, status, seats) values ($1, $2, 'active', 60)", [ids.firm, `cus_${t}`]);
    try {
      await expect(joinByDomain(second.id, ids.firm, second.email)).resolves.toBe(slugs.firm);
    } finally {
      await sql("delete from app.billing where workspace_id = $1", [ids.firm]);
      await sql("delete from app.invitations where workspace_id = $1", [ids.firm]);
      await sql("delete from app.memberships where workspace_id = $1 and user_id = $2", [ids.firm, second.id]);
      await inWorkspace(owner.id, slugs.firm, disableDomainJoining);
    }
  });

  it("closes the workspace when turned off, with an audit row", async () => {
    await inWorkspace(owner.id, slugs.team, disableDomainJoining);
    expect(await sql("select 1 from app.workspace_domains where workspace_id = $1", [ids.team])).toHaveLength(0);
    const audit = await sql<{ action: string }>(
      "select action from app.audit_log where workspace_id = $1 and action like 'domain.%' order by id",
      [ids.team],
    );
    expect(audit.map((a) => a.action)).toEqual(["domain.enabled", "domain.disabled"]);
    await expect(joinByDomain(second.id, ids.team, second.email)).rejects.toThrow(DOMAIN_COPY.closed);
  });

  it("closes the workspace when no owner or admin is left at the domain", async () => {
    await inWorkspace(owner.id, slugs.firm, (tx) => enableDomainJoining(tx, owner.email));
    expect((await joinableWorkspaces(second.id, second.email)).map((w) => w.id)).toContain(ids.firm);
    await sql("update app.users set email = $1 where id = $2", [`dora-moved-${t}@elsewhere.test`, owner.id]);
    try {
      expect((await joinableWorkspaces(second.id, second.email)).map((w) => w.id)).not.toContain(ids.firm);
      await expect(joinByDomain(second.id, ids.firm, second.email)).rejects.toThrow(JoinRefused);
    } finally {
      await sql("update app.users set email = $1 where id = $2", [owner.email, owner.id]);
    }
  });
});
