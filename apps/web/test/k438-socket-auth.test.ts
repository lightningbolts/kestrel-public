// K-438 (decision 0496): who may open a workspace's live socket. worker.ts asks the app first, as a
// plain GET through middleware (session, rate limit) and the live route (membership through
// lib/db): a signed-out request gets 401, a member of workspace X asking for workspace Y gets 403,
// and a client guest joins with their client only. Only then does the request reach the object.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { memoryLimiter } from "@/lib/ratelimit";
import { gate } from "@/lib/route";

const USER = "aaaaaaaa-0000-4000-8000-000000000001";
const WS_X = "bbbbbbbb-0000-4000-8000-00000000000a";
const CLIENT = "cccccccc-0000-4000-8000-000000000001";

const s = vi.hoisted(() => ({
  user: null as string | null,
  /** The workspaces the user belongs to, by slug. */
  memberships: new Map<string, { id: string; role: string; clientId: string | null }>(),
}));

vi.mock("@/lib/auth", () => ({ currentUserId: async () => s.user }));
vi.mock("@/lib/db", async (orig) => {
  const real = await orig<typeof import("@/lib/db")>();
  return {
    ...real,
    inWorkspace: async (userId: string, slug: string, fn: (tx: unknown) => unknown) => {
      const m = s.memberships.get(slug);
      if (!m) throw new real.NotFound("workspace");
      return fn({ ws: { id: m.id, slug, role: m.role, clientId: m.clientId, userId } });
    },
  };
});

const { GET } = await import("@/app/w/[ws]/live/route");
const { liveUpgrade, isLiveUpgrade } = await import("@/lib/live/upgrade");
const { SCOPE_HEADERS } = await import("@/lib/live/hub");

const params = (ws: string) => ({ params: Promise.resolve({ ws }) });

beforeEach(() => {
  s.user = USER;
  s.memberships.clear();
  s.memberships.set("x", { id: WS_X, role: "editor", clientId: null });
});

describe("the live route", () => {
  it("answers 401 without a session", async () => {
    s.user = null;
    expect((await GET(new Request("https://k.test/w/x/live"), params("x"))).status).toBe(401);
  });

  it("answers 403 for a workspace the user is not a member of", async () => {
    const res = await GET(new Request("https://k.test/w/y/live"), params("y"));
    expect(res.status).toBe(403);
  });

  it("gives a member the workspace with no client", async () => {
    const res = await GET(new Request("https://k.test/w/x/live"), params("x"));
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
    expect(await res.json()).toEqual({ workspaceId: WS_X, user: USER, client: null });
  });

  it("gives a client guest their client", async () => {
    s.memberships.set("x", { id: WS_X, role: "guest", clientId: CLIENT });
    expect(await (await GET(new Request("https://k.test/w/x/live"), params("x"))).json()).toEqual({
      workspaceId: WS_X,
      user: USER,
      client: CLIENT,
    });
  });

  it("never lets a guest without a client join as a member", async () => {
    s.memberships.set("x", { id: WS_X, role: "guest", clientId: null });
    expect((await GET(new Request("https://k.test/w/x/live"), params("x"))).status).toBe(403);
  });

  it("is behind the session gate like every other workspace route", async () => {
    const res = await gate({ pathname: "/w/x/live", sessionUserId: null, ip: "1.2.3.4", wantsJson: true }, memoryLimiter());
    expect(res?.status).toBe(401);
  });
});

describe("the socket door in worker.ts", () => {
  type Seen = { name: string | null; request: Request | null };
  function namespace(seen: Seen) {
    return {
      idFromName: (name: string) => {
        seen.name = name;
        return name;
      },
      get: () => ({
        fetch: async (request: Request) => {
          seen.request = request;
          return new Response("joined", { status: 200 });
        },
      }),
    };
  }

  /** The app as worker.ts runs it for the check: the gate, then the live route. */
  async function app(req: Request): Promise<Response> {
    const url = new URL(req.url);
    const blocked = await gate(
      { pathname: url.pathname, sessionUserId: req.headers.get("cookie") ? USER : null, ip: "1.2.3.4", wantsJson: true },
      memoryLimiter(),
    );
    if (blocked) return blocked;
    s.user = USER;
    return GET(req, params(url.pathname.split("/")[2]!));
  }

  function upgrade(path: string, headers: Record<string, string> = {}): Request {
    return new Request(`https://k.test${path}`, {
      headers: { upgrade: "websocket", origin: "https://k.test", cookie: "sb-auth=1", ...headers },
    });
  }

  it("catches only a WebSocket request for a workspace's live path", () => {
    expect(isLiveUpgrade(upgrade("/w/x/live"))).toBe(true);
    expect(isLiveUpgrade(new Request("https://k.test/w/x/live"))).toBe(false);
    expect(isLiveUpgrade(upgrade("/w/x/lists"))).toBe(false);
  });

  it("answers 401 to a signed-out socket and never reaches the object", async () => {
    const seen: Seen = { name: null, request: null };
    const req = new Request("https://k.test/w/x/live", { headers: { upgrade: "websocket", origin: "https://k.test" } });
    const res = await liveUpgrade(req, { WORKSPACE_LIVE: namespace(seen) }, app);
    expect(res.status).toBe(401);
    expect(seen.request).toBeNull();
  });

  it("answers 403 to a member of X opening Y's socket", async () => {
    const seen: Seen = { name: null, request: null };
    const res = await liveUpgrade(upgrade("/w/y/live"), { WORKSPACE_LIVE: namespace(seen) }, app);
    expect(res.status).toBe(403);
    expect(seen.request).toBeNull();
  });

  it("answers 403 to a page on another site", async () => {
    const seen: Seen = { name: null, request: null };
    const res = await liveUpgrade(upgrade("/w/x/live", { origin: "https://evil.example" }), { WORKSPACE_LIVE: namespace(seen) }, app);
    expect(res.status).toBe(403);
    expect(seen.request).toBeNull();
  });

  it("joins a member to their workspace's object with the checked scope, not the browser's", async () => {
    const seen: Seen = { name: null, request: null };
    let checked: Request | null = null;
    const res = await liveUpgrade(
      upgrade("/w/x/live", { [SCOPE_HEADERS.client]: CLIENT, [SCOPE_HEADERS.user]: "bbbbbbbb-0000-4000-8000-000000000999" }),
      { WORKSPACE_LIVE: namespace(seen) },
      (req) => {
        checked = req;
        return app(req);
      },
    );
    expect(res.status).toBe(200);
    expect(seen.name).toBe(WS_X);
    expect(seen.request!.headers.get(SCOPE_HEADERS.user)).toBe(USER);
    expect(seen.request!.headers.get(SCOPE_HEADERS.client)).toBe("");
    expect(seen.request!.headers.get("upgrade")).toBe("websocket");
    // The check is a plain GET: no upgrade, and none of the browser's scope headers.
    expect(checked!.headers.get("upgrade")).toBeNull();
    expect(checked!.headers.get(SCOPE_HEADERS.client)).toBeNull();
  });

  it("joins a client guest with their client", async () => {
    s.memberships.set("x", { id: WS_X, role: "guest", clientId: CLIENT });
    const seen: Seen = { name: null, request: null };
    await liveUpgrade(upgrade("/w/x/live"), { WORKSPACE_LIVE: namespace(seen) }, app);
    expect(seen.request!.headers.get(SCOPE_HEADERS.client)).toBe(CLIENT);
  });

  it("answers 429 when the rate limit refuses the check", async () => {
    const res = await liveUpgrade(upgrade("/w/x/live"), {}, async () => new Response("slow down", { status: 429 }));
    expect(res.status).toBe(429);
  });
});
