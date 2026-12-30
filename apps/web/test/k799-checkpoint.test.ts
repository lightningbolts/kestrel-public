import { describe, expect, it, vi } from "vitest";
import { Journal } from "@/lib/assistant/journal";
describe("completed-operation checkpoints", () => {
  it("replays finished calls from storage and only sends the unfinished operation", async () => {
    const saved: unknown[] = [];
    const journal = new Journal([], async (entry) => { saved.push(structuredClone(entry)); });
    const tool = vi.fn(async () => ({ text: "HB 1960", votes: [86, 9] }));
    await journal.run("tool", { name: "get_bill", args: { bill_id: "bill" } }, tool);
    const resumed = new Journal(saved as typeof journal.entries, async () => {});
    expect(await resumed.run("tool", { name: "get_bill", args: { bill_id: "bill" } }, tool)).toEqual({ text: "HB 1960", votes: [86, 9] });
    expect(tool).toHaveBeenCalledTimes(1);
    const model = vi.fn(async () => "Answer");
    expect(await resumed.run("model", "Next prompt", model)).toBe("Answer");
    expect(model).toHaveBeenCalledTimes(1);
  });
});
