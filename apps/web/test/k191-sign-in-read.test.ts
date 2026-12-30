// K-191: a signed-in request for a known user reads its app.users id with app.user_for in a
// read-only transaction, and calls app.sign_in (a write with a row lock) only to create a new
// user or to report a deleted one. Runs against the local database (KESTREL_DB_NAME).
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Client } from "pg";
import { admin, tag } from "./fixtures";
import type { Claims } from "@/lib/supabase";

let claims: Claims | null = null;

// The session cookie is present, so lib/auth asks the (stubbed) client for claims; without one it
// skips the call (K-415, decision 0473).
vi.mock("next/headers", () => ({
  cookies: async () => ({ getAll: () => [{ name: "sb-test-auth-token", value: "x" }], set: () => undefined }),
}));
vi.mock("@/lib/supabase", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/supabase")>()),
  authConfig: () => ({ url: "https://auth.test", key: "test", cookieDomain: undefined }),
  accessTokenFromCookies: () => (claims ? "access-token" : null),
  verifyAccessToken: async () => claims,
}));

const t = tag();
const made: string[] = [];
let sent: string[] = [];
const query = Client.prototype.query;

beforeEach(() => {
  sent = [];
  vi.spyOn(Client.prototype, "query").mockImplementation(function (this: Client, ...args: unknown[]) {
    if (typeof args[0] === "string") sent.push(args[0]);
    return (query as (...a: unknown[]) => unknown).apply(this, args);
  } as typeof Client.prototype.query);
  vi.resetModules();
});

afterEach(() => {
  vi.restoreAllMocks();
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from app.users where auth_user_id = any($1)", [made]);
  } finally {
    await c.end();
  }
});

/** currentUserId from a fresh module, so React's cache holds nothing from an earlier test. */
async function currentUserId(): Promise<string | null> {
  const auth = await import("@/lib/auth");
  return auth.currentUserId();
}

const writes = () => sent.filter((q) => /\bbegin\b/.test(q) && !q.includes("begin read only"));
const signIns = () => sent.filter((q) => q.includes("app.sign_in"));

describe("currentUserId", () => {
  it("creates a new user through app.sign_in", async () => {
    const sub = `k191_new_${t}`;
    made.push(sub);
    claims = { sub, email: `new-${t}@k191.test`, user_metadata: { full_name: "New User" } };
    const id = await currentUserId();
    expect(id).toMatch(/^[0-9a-f-]{36}$/);
    expect(signIns()).toHaveLength(1);
    const c = await admin();
    try {
      const r = await c.query("select email, name from app.users where id = $1", [id]);
      expect(r.rows[0]).toEqual({ email: `new-${t}@k191.test`, name: "New User" });
    } finally {
      await c.end();
    }
  });

  // K-1218 (decision 0989): a new reader's browser can ask several times at once, and each finds no account.
  it("gives a new reader one account when several requests come at once", async () => {
    for (let i = 0; i < 10; i++) {
      const sub = `k191_together_${i}_${t}`;
      made.push(sub);
      claims = { sub, email: `together-${i}-${t}@k191.test`, user_metadata: { full_name: "New Reader" } };
      const { signIn } = await import("@/lib/db");
      const ids = await Promise.all(Array.from({ length: 4 }, () => signIn(sub, { email: `together-${i}-${t}@k191.test`, name: "New Reader" })));
      expect(ids[0]).toMatch(/^[0-9a-f-]{36}$/);
      expect(new Set(ids).size).toBe(1);
      expect(await currentUserId()).toBe(ids[0]);
    }
  });

  it("finds an existing user in one read-only transaction, with no write", async () => {
    const sub = `k191_known_${t}`;
    made.push(sub);
    claims = { sub, email: `known-${t}@k191.test` };
    const first = await currentUserId();
    sent = [];
    vi.resetModules();
    const again = await currentUserId();
    expect(again).toBe(first);
    expect(signIns()).toEqual([]);
    expect(writes()).toEqual([]);
    expect(sent.filter((q) => q.includes("begin read only"))).toHaveLength(1);
    expect(sent.some((q) => q.includes("app.user_for"))).toBe(true);
  });

  it("returns null for an unknown account with no email, and makes no user", async () => {
    const sub = `k191_noemail_${t}`;
    made.push(sub);
    claims = { sub };
    expect(await currentUserId()).toBeNull();
    const c = await admin();
    try {
      const r = await c.query("select count(*)::int as n from app.users where auth_user_id = $1", [sub]);
      expect(r.rows[0].n).toBe(0);
    } finally {
      await c.end();
    }
  });

  it("refuses a deleted user", async () => {
    const sub = `k191_deleted_${t}`;
    made.push(sub);
    claims = { sub, email: `deleted-${t}@k191.test` };
    const id = await currentUserId();
    const c = await admin();
    try {
      await c.query("update app.users set deleted_at = now() where id = $1", [id]);
    } finally {
      await c.end();
    }
    vi.resetModules();
    await expect(currentUserId()).rejects.toThrow(/account deleted/);
  });

  it("returns null when signed out, with no database call", async () => {
    claims = null;
    expect(await currentUserId()).toBeNull();
    expect(sent).toEqual([]);
  });
});
