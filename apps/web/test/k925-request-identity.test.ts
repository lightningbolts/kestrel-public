// K-925 (decision 0826): a signed-in reader must never be treated as signed out, and never get
// another reader's identity, whatever React's request pointer does. The worst case is simulated by
// turning React's cache() into a process-wide memo, as it behaves when `currentRequest` stays on an
// old request. Identity and the private workspace vote must not depend on it.
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  ctx: null as object | null,
  cookie: null as string | null,
  verify: [] as string[],
  users: new Map<string, string>(),
  userFor: [] as string[],
  failNextUserFor: false,
}));

// React's cache() as a process-wide memo: the stuck pointer's worst case.
vi.mock("react", async (importActual) => {
  const actual = await importActual<typeof import("react")>();
  return {
    ...actual,
    cache: <A extends unknown[], R>(fn: (...a: A) => R) => {
      const memo = new Map<string, R>();
      return (...a: A): R => {
        const k = JSON.stringify(a);
        if (!memo.has(k)) memo.set(k, fn(...a));
        return memo.get(k) as R;
      };
    },
  };
});
vi.mock("@opennextjs/cloudflare", () => ({
  getCloudflareContext: () => {
    if (!state.ctx) throw new Error("no context");
    return { ctx: state.ctx, env: {}, cf: undefined };
  },
}));
vi.mock("next/headers", () => ({
  cookies: async () => ({
    getAll: () => (state.cookie === null ? [] : [{ name: "sb-test-auth-token", value: state.cookie }]),
    set: () => undefined,
  }),
  headers: async () => new Headers(),
}));
vi.mock("next/navigation", () => ({
  redirect: (to: string) => {
    throw new Error(`redirect:${to}`);
  },
}));
// The cookie value is the access token; the token "bad" does not verify. The claims carry the user.
vi.mock("@/lib/supabase", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/supabase")>()),
  authConfig: () => ({ url: "https://auth.test", key: "test", cookieDomain: undefined }),
  accessTokenFromCookies: (getAll: () => { value: string }[]) => getAll()[0]?.value || null,
  verifyAccessToken: async (token: string, _u: string, _k: string, onFailure?: (r: string) => void) => {
    state.verify.push(token);
    if (token === "bad") {
      onFailure?.("signature");
      return null;
    }
    return { sub: `auth-${token}`, email: `${token}@example.test` };
  },
}));
vi.mock("@/lib/db", () => ({
  userFor: async (authId: string) => {
    state.userFor.push(authId);
    if (state.failNextUserFor) {
      state.failNextUserFor = false;
      throw new Error("db down");
    }
    return state.users.get(authId) ?? null;
  },
  signIn: async () => null,
}));

import { currentUserId, hasSession } from "@/lib/auth";

const request = () => ({});

function as(token: string | null, ctx: object | null = request()) {
  state.cookie = token;
  state.ctx = ctx;
}

beforeEach(() => {
  state.ctx = null;
  state.cookie = null;
  state.verify = [];
  state.userFor = [];
  state.failNextUserFor = false;
  state.users = new Map([
    ["auth-A", "user-A"],
    ["auth-B", "user-B"],
  ]);
  vi.restoreAllMocks();
});

describe("identity with React's cache stuck on an old request", () => {
  it("gives user A their own identity after an anonymous request", async () => {
    as(null);
    expect(await currentUserId()).toBeNull();
    as("A");
    expect(await currentUserId()).toBe("user-A");
    expect(await hasSession()).toBe(true);
  });

  it("gives user B their own identity after user A, never A's", async () => {
    as("A");
    expect(await currentUserId()).toBe("user-A");
    as("B");
    expect(await currentUserId()).toBe("user-B");
    as("A");
    expect(await currentUserId()).toBe("user-A");
  });

  it("gives a different token in the very same context its own user", async () => {
    const shared = request();
    as("A", shared);
    expect(await currentUserId()).toBe("user-A");
    as("B", shared);
    expect(await currentUserId()).toBe("user-B");
    as(null, shared);
    expect(await currentUserId()).toBeNull();
  });

  it("verifies a token once per request and reuses it for the same token", async () => {
    as("A");
    await currentUserId();
    await currentUserId();
    await hasSession();
    expect(state.verify).toEqual(["A"]);
    expect(state.userFor).toEqual(["auth-A"]);
  });

  it("does not memoize outside a Worker request", async () => {
    as("A", null);
    await currentUserId();
    await currentUserId();
    expect(state.verify).toEqual(["A", "A"]);
  });

  it("retries a lookup that rejected, in the same request", async () => {
    as("A");
    state.failNextUserFor = true;
    await expect(currentUserId()).rejects.toThrow("db down");
    expect(await currentUserId()).toBe("user-A");
  });
});

describe("a lost identity is visible", () => {
  it("warns once, with a reason and no token, when a cookie is present but identity is null", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    as("bad");
    expect(await currentUserId()).toBeNull();
    expect(await currentUserId()).toBeNull();
    expect(warn).toHaveBeenCalledTimes(1);
    expect(warn).toHaveBeenCalledWith("auth.sessionClaims failed", { reason: "signature" });
    expect(JSON.stringify(warn.mock.calls)).not.toContain("bad@");
  });

  it("warns when a verified user has no resolvable account", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    state.users.clear();
    as("A");
    expect(await currentUserId()).toBeNull();
    expect(warn).toHaveBeenCalledWith("auth.currentUserId failed", { reason: "no-account" });
    expect(JSON.stringify(warn.mock.calls)).not.toContain("example.test");
  });

  it("stays quiet for a signed-out request with no cookie", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    as(null);
    expect(await currentUserId()).toBeNull();
    expect(warn).not.toHaveBeenCalled();
  });
});
