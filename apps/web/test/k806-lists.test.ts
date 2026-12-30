import { describe, expect, it } from "vitest";
import { handleArgumentNames, resolveList } from "@/lib/assistant/resolve";

const L1 = "11111111-1111-4111-8111-111111111111";
const L2 = "22222222-2222-4222-8222-222222222222";
const SPACES = {
  workspaces: [
    { workspace: "acme", name: "Acme Strategies", lists: [
      { list_id: L1, name: "Housing", client: null, bills: 4 },
      { list_id: L2, name: "Energy and data centers", client: "Grid Co", bills: 2 },
    ] },
  ],
};

function search(calls: string[], value: unknown = SPACES) {
  return async (name: string) => { calls.push(name); return value; };
}

describe("list tools take a list's name, or none (K-806)", () => {
  it("resolves a list name to its id and workspace", async () => {
    const calls: string[] = [];
    expect(await resolveList("get_list", { list_id: "housing" }, search(calls))).toEqual({ kind: "ok", args: { workspace: "acme", list_id: L1 } });
    expect(await resolveList("get_list", { name: "energy" }, search(calls))).toEqual({ kind: "ok", args: { workspace: "acme", list_id: L2 } });
    expect(calls).toEqual(["list_workspaces", "list_workspaces"]);
  });

  it("returns the reader's lists to choose from when none is named", async () => {
    const out = await resolveList("get_list", {}, search([]));
    expect(out).toMatchObject({ kind: "choose", field: "list_id", query: "your lists" });
    expect(out.kind === "choose" && out.candidates.map((c) => c.name)).toEqual(["Housing", "Energy and data centers"]);
  });

  it("fills a missing workspace for a real list id, and leaves a complete call alone", async () => {
    const calls: string[] = [];
    expect(await resolveList("get_list", { list_id: L2 }, search(calls))).toEqual({ kind: "ok", args: { workspace: "acme", list_id: L2 } });
    expect(await resolveList("get_list", { workspace: "acme", list_id: L1 }, search(calls))).toEqual({ kind: "ok", args: { workspace: "acme", list_id: L1 } });
    expect(calls).toHaveLength(1);
  });

  it("gives recent_events the reader's only workspace", async () => {
    expect(await resolveList("recent_events", {}, search([]))).toEqual({ kind: "ok", args: { workspace: "acme" } });
  });

  it("says when the reader has no lists, and lets list names through the browser check", async () => {
    expect(await resolveList("get_list", { list_id: "Housing" }, search([], { workspaces: [] }))).toEqual({ kind: "none", field: "list_id", query: "Housing" });
    expect(handleArgumentNames("get_list")).toContain("name");
    expect(await resolveList("get_bill", { bill_id: "x" }, search([]))).toEqual({ kind: "ok", args: { bill_id: "x" } });
  });
});
