import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { expect, it } from "vitest";

const runner = readFileSync("../../scripts/ask-harness/runner.js", "utf8");
const { questions } = JSON.parse(readFileSync("../../scripts/ask-harness/questions.json", "utf8"));

it("scores each turn, including saves and source disclosures", () => {
  const window = { fetch: async () => {} };
  runInNewContext(runner, { window, setTimeout });
  const { askHarness } = window as typeof window & { askHarness: {
    results: unknown[]; score: (entries: unknown[]) => string[];
  } };
  const entries = questions.filter((q: { tier?: string; turns?: unknown[] }) => q.turns && q.tier !== "hard");
  expect(entries.length).toBeGreaterThanOrEqual(4);
  expect(askHarness.score(entries)).toHaveLength(9);
  const q = { id: "test", question: "What?", tools: [], must: [], mustNot: [] };
  askHarness.results = [{ id: "test", answer: "Answer", calls: [], sourceCount: 130, sourcesCollapsed: false, sourceLabelCount: 130, saveFailed: true }];
  expect(askHarness.score([q])[0]).toMatch(/FAIL.*sources.*save/i);
});

it.each([
  [false, "Ask harness", ["Not now"], "normal"],
  [true, "Ask harness extra", ["Not now"], "normal"],
  [true, "Ask harness", ["Confirm", "Undo"], "normal"],
  [true, "Ask harness", ["Not now"], "already present"],
  [true, "Ask harness", ["Confirm", "Undo"], "read fails"],
] as const)("checks exact list and verifies membership after the card (%s, %s)", async (confirmActions, name, expected, scenario) => {
  const clicks: string[] = [];
  let present = scenario === "already present", dismissed = false, undone = false;
  const args = { listId: "list", billId: "bill", slug: "demo" };
  const list = { list_id: args.listId, workspace: args.slug, name };
  const bill = { bill_id: args.billId, identifier: "HB 1960", state: "WA" };
  const item = { kind: "add_to_list", args, label: "Add HB 1960 to " + name };
  const card = {
    querySelectorAll: (s: string) => s === "button" ? ["Not now", "Confirm", ...(present ? ["Undo"] : [])].map(textContent => ({
      textContent, click() {
        clicks.push(textContent);
        if (textContent === "Not now") dismissed = true;
        if (textContent === "Confirm") present = true;
        if (textContent === "Undo") { present = false; undone = true; }
      },
    })) : [item],
    querySelector: (s: string) => s.includes("result") ? { textContent: undone ? "Undone" : "" } : { textContent: item.label, checked: true },
    get isConnected() { return !dismissed; },
  };
  const turn = { querySelectorAll: () => [card], querySelector: () => dismissed ? null : card };
  let reads = 0;
  const window = { fetch: async () => {
    reads++;
    if (scenario === "read fails" && reads === 2) throw new Error("read failed");
    return Response.json({ result: { ...list, total_bills: Number(present), bills: present ? [bill] : [] } });
  } };
  runInNewContext(runner, { window, setTimeout, performance, console });
  const harness = (window as unknown as { askHarness: { checkAction: (...args: unknown[]) => Promise<unknown> } }).askHarness;
  const action = harness.checkAction(turn, { list, bill, card: { items: [item] }, token: "t" }, confirmActions);
  if (scenario === "read fails") {
    await expect(action).rejects.toThrow("read failed");
    expect(reads).toBe(3);
  } else await action;
  expect(clicks).toEqual(expected);
  expect(reads).toBeGreaterThanOrEqual(2);
  expect(present).toBe(scenario === "already present");
});
