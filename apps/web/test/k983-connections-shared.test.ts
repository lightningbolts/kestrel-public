// K-983 (decision 0877): a Connections graph is read once and shared, and one that lost a group to
// a failed query is shown but never stored.
import type { ClientBase } from "pg";
import { beforeEach, expect, it, vi, type Mock } from "vitest";

const store = vi.hoisted(() => new Map<string, string>());
vi.mock("next/cache", () => ({
  unstable_cache: (fill: () => Promise<string>, parts: string[]) => async () => {
    const key = parts.join(",");
    if (key.includes("bill-lobby-graph")) throw new Error("the cache could not answer");
    if (!store.has(key)) store.set(key, await fill());
    return store.get(key)!;
  },
}));
vi.mock("@/lib/data/connections", async (orig) => ({
  ...(await orig<object>()),
  loadConnectionsGraph: vi.fn(),
  loadFeaturedConnectionsGraph: vi.fn(),
}));

const { loadConnectionsGraph, loadFeaturedConnectionsGraph } = await import("@/lib/data/connections");
const { sharedConnectionsGraph, sharedFeaturedGraph } = await import("@/lib/data/connectionsShared");
const { addLobbyRuleEdges } = await import("@/lib/data/connectionsLobbyRules");
const load = loadConnectionsGraph as Mock;

const graph = (label: string) => ({ center: { key: "person:1", id: "1", kind: "person", label }, nodes: [], edges: [], asOf: "2026-12-23T00:00:00.000Z" });
/** A loader that runs one query and, as the real ones do, shows what it has when the query fails. */
const loader = (sql: string, label: string) => async (client: ClientBase) => {
  await client.query("savepoint one");
  await client.query(sql).catch(() => client.query("rollback to savepoint one"));
  return graph(label);
};

beforeEach(() => {
  store.clear();
  vi.clearAllMocks();
});

it("reads a graph once for every reader, apart from other scopes and the panel", async () => {
  load.mockImplementation(loader("select 1", "whole"));
  const id = `one-${Math.random()}`;
  expect(await sharedConnectionsGraph("person", id, "state")).toEqual(graph("whole"));
  expect(await sharedConnectionsGraph("person", id, "state")).toEqual(graph("whole"));
  expect(load).toHaveBeenCalledTimes(1);
  await sharedConnectionsGraph("person", id, "all");
  await sharedConnectionsGraph("person", id, "state", { lobbyRulesOnly: true });
  expect(load).toHaveBeenCalledTimes(3);
  expect(load.mock.calls[2]!.slice(1)).toEqual(["person", id, "state", { lobbyRulesOnly: true }]);
});

it("shows a graph that lost a query, and stores only a whole one", async () => {
  const id = `two-${Math.random()}`;
  load.mockImplementation(loader("select 1 / 0", "partial"));
  expect(await sharedConnectionsGraph("person", id, "state")).toEqual(graph("partial"));
  expect(store.size).toBe(0);
  load.mockImplementation(loader("select 1", "whole"));
  expect(await sharedConnectionsGraph("person", id, "state")).toEqual(graph("whole"));
  expect(store.size).toBe(1);
});

it("keeps one entry for a record's id in either case", async () => {
  load.mockImplementation(loader("select 1", "whole"));
  const id = "ab000000-0000-4000-8000-00000000c983";
  await sharedConnectionsGraph("bill", id, "state");
  await sharedConnectionsGraph("bill", id.toUpperCase(), "state");
  expect(load).toHaveBeenCalledTimes(1);
  expect(load.mock.calls[0]![2]).toBe(id);
  expect(store.size).toBe(1);
});

it("stores no graph whose lobbying read failed outside its own queries", async () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  const id = "ab000000-0000-4000-8000-00000001c983";
  load.mockImplementation(async (client: ClientBase) => {
    const center = { key: `bill:${id}`, id, kind: "bill" as const, label: "WA HB 1", sublabel: "", href: "/" };
    await addLobbyRuleEdges(client, center, () => undefined, { more: [], notes: [], noteLinks: [], sources: [] });
    return graph("no lobbying");
  });
  expect(await sharedConnectionsGraph("bill", id, "state")).toEqual(graph("no lobbying"));
  expect(store.size).toBe(0);
});

it("stores no miss, and shares the opening graph", async () => {
  load.mockResolvedValue(null);
  expect(await sharedConnectionsGraph("person", `three-${Math.random()}`, "state")).toBeNull();
  expect(store.size).toBe(0);
  (loadFeaturedConnectionsGraph as Mock).mockImplementation(loader("select 1", "featured"));
  await sharedFeaturedGraph();
  expect(await sharedFeaturedGraph()).toEqual(graph("featured"));
  expect(loadFeaturedConnectionsGraph).toHaveBeenCalledTimes(1);
});
