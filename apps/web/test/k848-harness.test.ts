import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { expect, it, vi } from "vitest";
const read = (file: string) => readFileSync("../../scripts/ask-harness/" + file, "utf8");
const sandbox = {} as { askHarnessScoring: {
  score: (q: unknown, r: unknown) => string[];
  turns: (entries: unknown[]) => { must: string[]; mustNot: string[] }[];
}};
runInNewContext(read("runner.js"), sandbox);
const { score, turns } = sandbox.askHarnessScoring;
it("retains 25 base turns and adds 19 hard turns with valid patterns", () => {
  const { questions } = JSON.parse(read("questions.json"));
  const hard = questions.filter((q: { tier?: string }) => q.tier === "hard");
  expect(hard).toHaveLength(15);
  expect(turns(hard)).toHaveLength(19);
  expect(turns(questions)).toHaveLength(44);
  for (const q of turns(hard)) for (const p of [...q.must, ...q.mustNot]) new RegExp(p, "im");
});

it("checks the mode budget, Markdown headings and source disclosure", () => {
  const q = { must: ["^#{1,4} "], mustNot: [], tools: [], maxCalls: 1 };
  const result = { mode: "keyed", model: "test", calls: [{}, {}], answer: "Title", markdown: "Memo\n## Title", saveFailed: false,
    sourceCount: 130, sourceLabelCount: 130, sourcesCollapsed: true };
  expect(score(q, result)).toEqual([]);
  expect(score({ ...q, maxCallsKeyed: 1 }, result)).toHaveLength(1);
  expect(score(q, { ...result, mode: "on-device", sourcesCollapsed: false })).toHaveLength(2);
  expect(score(q, { ...result, sourceLabelCount: 8 })).toHaveLength(1);
});

it("cancels a keyed position and alert card even with confirmation enabled", async () => {
  const items = [{ kind: "position", label: "Set HB 1960 to support", args: { billId: "hb" } },
    { kind: "alert", label: "Set alert for HB 1960", args: { kind: "bill", id: "hb" } }];
  const card = { id: "card", workspace: { id: "ws", name: "Team" }, items };
  const window = { fetch: vi.fn() };
  runInNewContext(read("runner.js"), { window, setTimeout });
  const runner = (window as unknown as { askHarness: {
    checkAction: (...args: unknown[]) => Promise<string>;
  } }).askHarness;
  const click = vi.fn();
  const panel = { isConnected: false, querySelector: () => ({textContent: "Team"}),
    querySelectorAll: (s: string) => s === "button" ? [{ textContent: "Not now", click }, { textContent: "Confirm" }] :
      items.map(item => ({ querySelector: () => ({ checked: true, textContent: item.label }) })) };
  const turn = { querySelector: () => panel, querySelectorAll: () => [panel] };
  expect(await runner.checkAction(turn, { card, mode: "keyed" }, true, "position-alert")).toBe("cancelled");
  expect(click).toHaveBeenCalledOnce();
  expect(window.fetch).not.toHaveBeenCalled();
});

it("verifies and cancels every bill on a keyed list card", async () => {
  const list = { workspace: "team", list_id: "first", name: "Ask harness", bills: [], total_bills: 0 };
  const items = [1, 2, 3].map(n => ({ kind: "add_to_list", label: "Add HB " + n + " to Ask harness",
    args: { slug: "team", listId: "first", billId: String(n) } }));
  const window = { fetch: vi.fn(async (_, { body }) => {
    const { start, name, args } = JSON.parse(body);
    if (start) return Response.json({ turn: "read" });
    return Response.json({ result: name === "get_list" ? list :
      { bill_id: args.bill_id, identifier: "HB " + args.bill_id, state: "WA" } });
  }) };
  runInNewContext(read("runner.js"), { window, setTimeout });
  const runner = (window as unknown as { askHarness: { checkAction: (...args: unknown[]) => Promise<string> } }).askHarness;
  const cancel = vi.fn();
  const panel = { isConnected: false, querySelector: () => ({ textContent: "Team" }),
    querySelectorAll: (s: string) => s === "button" ? [{ textContent: "Not now", click: cancel }, { textContent: "Confirm" }] :
      items.map(item => ({ querySelector: () => ({ checked: true, textContent: item.label }) })) };
  const turn = { querySelector: () => panel, querySelectorAll: () => [panel] };
  const card = { id: "id", workspace: { name: "Team" }, items };
  expect(await runner.checkAction(turn, { card, mode: "keyed" }, true, "add-three")).toBe("cancelled");
  expect(window.fetch).toHaveBeenCalledTimes(7);
  expect(cancel).toHaveBeenCalledOnce();
});
