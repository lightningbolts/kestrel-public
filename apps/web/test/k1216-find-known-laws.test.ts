import { describe, expect, it } from "vitest";
import { SEND_MOST, chooseSections, sectionsToRead, spellings } from "@/lib/topics/law/find";
import { isEnough, pooled, shareRoom, type LawPlan, type Settled } from "@/lib/topics/law/plan";

describe("K-1216: a known law reaches the model", () => {
  it("looks for a word by every way a code spells it", () => {
    expect(spellings("nonprofit board")).toEqual(["non profit board"]);
    expect(spellings("non-profit")).toEqual(["non profit", "nonprofit"]);
    expect(spellings("low-wage worker")).toEqual(["low wage worker"]);
    for (const plain of ["roof panel", "nonce", "cost"]) expect(spellings(plain)).toEqual([]);
  });

  it("reads all that was read before, then each question's next finds", () => {
    const plan = { policies: [{ key: "a", label: "Kites", question: "How high?", answers: [] }, { key: "b", label: "Strings", question: "How long?", answers: [] }] } as unknown as LawPlan;
    const asked = [0, 1].flatMap((q) => Array.from({ length: 12 }, (_, i) => ({ q, cite: `${"ab"[q]}${i}`, heading: null })));
    const named = Array.from({ length: 30 }, (_, i) => ({ cite: `h${i}`, heading: "Kites", named: true, under: false }));
    const before = chooseSections(asked, named, plan).map((s) => s.cite);
    const got = sectionsToRead(asked, named, plan);
    expect(got.slice(0, 24).map((s) => s.cite)).toEqual(before);
    expect(before).toContain("h0");
    expect(got.slice(24, 26).map((s) => s.cite)).toEqual(["a5", "b5"]);
    expect(got).toHaveLength(SEND_MOST);
    // Found sixth by a question, it is still that question's own section.
    expect(got.find((s) => s.cite === "a5")!.asked).toEqual([0]);
  });

  it("sends a part of every section, short ones whole", () => {
    expect(shareRoom([100, 9_000, 400, 9_000], 6_500)).toEqual([100, 3_000, 400, 3_000]);
    expect(shareRoom([100, 200], 6_500)).toEqual([100, 200]);
    expect(shareRoom([9_000, 9_000, 400], 4_400, [3, 1, 1])).toEqual([3_000, 1_000, 400]);
    const many = shareRoom(Array.from({ length: 36 }, () => 18_000), 96_000);
    expect(Math.min(...many)).toBeGreaterThan(2_600);
    expect(many.reduce((a, b) => a + b, 0)).toBeLessThanOrEqual(96_000);
  });

  it("counts a state for a question when either try proved it", () => {
    const read = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J"];
    const policy = (key: string, question: string) => ({ key, label: key, question, help: "", kinds: true as const, answers: [{ key: "a", label: "a", short: "a" }] });
    const plan = { name: "Kites", terms: ["kite", "kites"], policies: [policy("notice", "Must a flyer tell anyone first?"), policy("height", "How high may a kite go?")] } as LawPlan;
    const one = (yes: Record<string, string[]>): Settled => ({ plan, looked: 10, reach: Object.fromEntries(Object.entries(yes).map(([k, v]) => [k, v.length])), seen: Object.fromEntries(Object.entries(yes).map(([k, v]) => [k, { yes: v, read }])) });
    const first = one({ notice: ["A", "B", "C", "D"], height: ["A", "B", "C"] });
    const second = one({ notice: ["C", "D", "E"], height: ["D", "E", "F"] });
    expect([isEnough(first), isEnough(second)]).toEqual([false, false]);
    const both = pooled(second, first);
    expect(both.reach).toEqual({ notice: 5, height: 6 });
    expect(isEnough(both)).toBe(true);
    // Trying again finds no state twice, and states read only once count as read.
    expect(pooled(second, both).reach).toEqual({ notice: 5, height: 6 });
    const elsewhere: Settled = { ...second, seen: { notice: { yes: [], read: read.map((s) => s + "2") }, height: { yes: [], read: read.map((s) => s + "2") } }, reach: { notice: 0, height: 0 } };
    expect(pooled(elsewhere, both).reach).toEqual({ notice: 3, height: 3 });
  });
});
