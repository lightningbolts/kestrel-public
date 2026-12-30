// K-847: on the reader's own key, the Gemini harness showed answers with record codes
// ("Stage: in_second_chamber").
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { plainAnswer } from "@/lib/assistant/onDevice/plain";

describe("a key model's finished answer", () => {
  it("is put in plain words like an on-device one", () => {
    const turn = readFileSync("lib/assistant/turn.ts", "utf8");
    expect(turn).toMatch(/answer = withTrueSeats\(plainAnswer\(answer\), members\);/);
    const out = plainAnswer("[A 5205](https://x.test/bills/nj/a-5205) - Stage: in_second_chamber; S 4631 - Stage: to_executive");
    expect(out).not.toMatch(/in_second_chamber|to_executive/);
    expect(out).toContain("[A 5205](https://x.test/bills/nj/a-5205)");
  });
});
