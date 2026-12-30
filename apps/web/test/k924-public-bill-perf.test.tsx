import type { ClientBase } from "pg";
import { expect, it, vi } from "vitest";
import { billClassification, billIsSimpleResolution } from "@/app/(public)/bills/[state]/[session]/[id]/resolution";
import { billTag, sharedKey } from "@/lib/cache";
import { asUser } from "@/lib/db";
import { trackTargets, trackTargetsOn } from "@/lib/data/track";
import { lawWorkspace, lawWorkspaceOn } from "@/lib/data/statuteOverlay";
import { runInBackground } from "@/lib/waitUntil";

const { context, query, cached } = vi.hoisted(() => {
  const entries = new Map<string, string>();
  return {
    context: vi.fn(),
    query: vi.fn(),
    cached: vi.fn((fill: () => Promise<string>, [key]: [string]) => async () => {
      if (!entries.has(key)) entries.set(key, await fill());
      return entries.get(key);
    }),
  };
});
vi.mock("@opennextjs/cloudflare", () => ({ getCloudflareContext: context }));
vi.mock("next/cache", () => ({ unstable_cache: cached }));
vi.mock("@/lib/data/public", () => ({ withPublic: (read: (client: unknown) => unknown) => read({ query }) }));

it("shares the tagged classification between metadata and the bill page", async () => {
  query.mockResolvedValue({ rows: [{ classification: ["resolution"] }] });
  expect(await billClassification("b")).toEqual(["resolution"]);
  expect(await billIsSimpleResolution("b")).toBe(true);
  expect(query).toHaveBeenCalledTimes(1);
  expect(cached).toHaveBeenCalledWith(expect.any(Function), [sharedKey(["bill-classification", "b"])],
    expect.objectContaining({ tags: ["shared", billTag("b")] }));
});

it("registers a pending write with the Worker and absorbs its failure", async () => {
  const waitUntil = vi.fn();
  context.mockResolvedValueOnce({ ctx: { waitUntil } });
  let fail!: () => void;
  const write = new Promise<void>((_, reject) => { fail = () => reject(new Error("write")); });
  await runInBackground(() => write);
  expect(context).toHaveBeenCalledWith({ async: true });
  expect(waitUntil).toHaveBeenCalledTimes(1);
  fail();
  await expect(waitUntil.mock.calls[0]![0]).resolves.toBeUndefined();
});

it.each(["throws", "missing waitUntil"])("awaits a failed write locally when context %s", async (mode) => {
  if (mode === "throws") context.mockRejectedValueOnce(new Error("local"));
  else context.mockResolvedValueOnce({ ctx: {} });
  const write = vi.fn(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
    throw new Error("write");
  });
  await runInBackground(write);
  expect(write).toHaveBeenCalledTimes(1);
  expect(write.mock.settledResults[0]?.type).toBe("rejected");
});

it("returns both standalone results with one read-only transaction and one local user setting", async () => {
  const sql = vi.fn(async (statement: string) => {
    if (statement.includes("app.watchlists")) return { rows: [{ id: "l", workspaceId: "w", name: "List", billIds: ["b"] }] };
    if (statement.includes("app.workspaces")) return { rows: [{ id: "w", slug: "team", name: "Team", role: "owner", plan: "free" }] };
    return { rows: [] };
  });
  const client = { query: sql } as unknown as ClientBase;
  const expected = [await trackTargets("u", ["b"], { client }), await lawWorkspace("u", "team", { client })];
  sql.mockClear();
  const result = await asUser("u", (_db, tx) =>
    Promise.all([trackTargetsOn(tx, "u", ["b"]), lawWorkspaceOn(tx, "u", "team")]), { client, readOnly: true });
  expect(result).toEqual(expected);
  expect(result[0].workspaces[0]?.lists[0]?.billIds).toEqual(["b"]);
  expect(result[1]?.slug).toBe("team");
  const statements = sql.mock.calls.map(([statement]) => statement);
  expect(statements.filter((s) => s.startsWith("begin"))).toEqual([
    expect.stringContaining("begin read only; select set_config('app.user_id', 'u', true)"),
  ]);
  expect(statements.filter((s) => s === "commit")).toHaveLength(1);
});
