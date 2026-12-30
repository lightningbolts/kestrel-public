// K-892 (decision 0795): the scope query parameter on /api/connections. A bogus scope is a 400,
// the parsed scope passes through to the loader, and the route stays public.
import { describe, expect, it, vi, type Mock } from "vitest";

vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined }) }));
vi.mock("@/lib/auth", () => ({ currentUserId: async () => null }));
vi.mock("@/lib/data/connections", async (orig) => {
  const mod = await orig<typeof import("@/lib/data/connections")>();
  return { ...mod, loadConnectionsGraph: vi.fn(), findConnectionPath: vi.fn() };
});

const { GET } = await import("@/app/api/connections/route");
const {
  loadConnectionsGraph,
  findConnectionPath,
  parseScope,
  isEntityKind,
} = await import("@/lib/data/connections");
const { isPublicPath } = await import("@/lib/route");

const fakeGraph = {
  center: { key: "bill:1", id: "1", kind: "bill", label: "WA HB 101", sublabel: "A bill", href: "/bills/wa/2025-26/hb-101" },
  nodes: [{ key: "bill:1", id: "1", kind: "bill", label: "WA HB 101", sublabel: "A bill", href: "/bills/wa/2025-26/hb-101" }],
  edges: [],
  asOf: "2026-12-19T00:00:00.000Z",
  scopeAvailable: true,
};

describe("K-892 /api/connections scope", () => {
  it("parses scope: null defaults to state, bogus is invalid", () => {
    expect(parseScope(undefined)).toBe("state");
    expect(parseScope(null)).toBe("state");
    expect(parseScope("state")).toBe("state");
    expect(parseScope("all")).toBe("all");
    expect(parseScope("bogus")).toBeNull();
    expect(isEntityKind("bill")).toBe(true);
  });

  it("answers 400 to a bogus scope", async () => {
    const res = await GET(new Request("http://localhost/api/connections?kind=bill&id=1&scope=bogus"));
    expect(res.status).toBe(400);
  });

  it("passes the parsed scope through to the loader (default state, all when asked)", async () => {
    (loadConnectionsGraph as Mock).mockResolvedValue(fakeGraph);
    await GET(new Request("http://localhost/api/connections?kind=bill&id=1&scope=all"));
    expect((loadConnectionsGraph as Mock).mock.calls.at(-1)!.slice(1)).toEqual(["bill", "1", "all"]);

    await GET(new Request("http://localhost/api/connections?kind=bill&id=1"));
    expect((loadConnectionsGraph as Mock).mock.calls.at(-1)!.slice(1)).toEqual(["bill", "1", "state"]);
  });

  it("passes the scope through the path finder too", async () => {
    (findConnectionPath as Mock).mockResolvedValue({
      from: fakeGraph.center,
      to: fakeGraph.center,
      found: true,
      steps: [],
      graph: fakeGraph,
    });
    await GET(new Request("http://localhost/api/connections?fromKind=bill&fromId=1&toKind=person&toId=2&scope=all"));
    expect((findConnectionPath as Mock).mock.calls.at(-1)!.slice(1)).toEqual([
      { kind: "bill", id: "1" },
      { kind: "person", id: "2" },
      "all",
    ]);
  });

  it("stays a public route", () => {
    expect(isPublicPath("/connections")).toBe(true);
    expect(isPublicPath("/api/connections")).toBe(true);
  });
});
