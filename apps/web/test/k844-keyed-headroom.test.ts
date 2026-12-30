// K-844: the reader's own key must not be held to limits sized for the on-device model.
import { describe, expect, it } from "vitest";
import { FailedCalls, KEYED_FAILURE_LIMITS, ON_DEVICE_FAILURE_LIMITS } from "@/lib/assistant/failures";
import { TURN_MS } from "@/lib/assistant/turn";
import { readFileSync } from "node:fs";

describe("keyed turn headroom", () => {
  it("gives a keyed turn 15 minutes and 16,384 output tokens a call", () => {
    expect(TURN_MS).toBe(900_000);
    expect(readFileSync("lib/assistant/turn.ts", "utf8")).toMatch(/const MAX_TOKENS = 16_384;/);
  });

  it("lets a keyed turn recover from three failures in a row", () => {
    const f = new FailedCalls(KEYED_FAILURE_LIMITS);
    for (const id of ["a", "b", "c"]) f.record("get_bill", { bill_id: id }, false, "Not found");
    expect(f.stopped).toBe(false);
    f.record("get_bill", { bill_id: "d" }, false, "Not found");
    expect(f.stopped).toBe(true);
  });

  it("tells a keyed model a call already failed once before stopping it", () => {
    const f = new FailedCalls(KEYED_FAILURE_LIMITS);
    f.record("get_bill", { bill_id: "a" }, false, "Not found");
    expect(f.repeat("get_bill", { bill_id: "a" })).toContain("already failed");
    expect(f.stopped).toBe(false);
    f.repeat("get_bill", { bill_id: "a" });
    expect(f.stopped).toBe(true);
  });

  it("keeps the on-device limits as they were", () => {
    expect(ON_DEVICE_FAILURE_LIMITS).toEqual({ inARow: 2, repeats: 1 });
    const f = new FailedCalls();
    f.record("get_bill", { bill_id: "a" }, false, "Not found");
    f.repeat("get_bill", { bill_id: "a" });
    expect(f.stopped).toBe(true);
  });

  it("keeps a paused turn's repeat count across a resume", () => {
    const f = new FailedCalls(KEYED_FAILURE_LIMITS);
    f.record("get_bill", { bill_id: "a" }, false, "Not found");
    f.repeat("get_bill", { bill_id: "a" });
    const g = new FailedCalls(KEYED_FAILURE_LIMITS);
    g.restore(JSON.parse(JSON.stringify(f.snapshot())));
    g.repeat("get_bill", { bill_id: "a" });
    expect(g.stopped).toBe(true);
  });
});
