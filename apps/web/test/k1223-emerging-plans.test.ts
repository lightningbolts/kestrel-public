// K-1223 (decision 0991): emerging topics with real enacted law, short acronyms like AI/EV, 3-word
// fits and heading quotes during planning, empty-vocabulary pooling guard, and leaked help stripping.
import { describe, expect, it } from "vitest";
import { asPolicyTopic, type StoredLaw } from "@/lib/topics/law/compare";
import { isEnough, parsePlan, pooled, unbalanced, type LawPlan, type Settled } from "@/lib/topics/law/plan";

const policy = (key: string, label: string, question: string, about = ["ai", "artificial intelligence"], says = ["disclosure", "notice"]) => ({
  key, label, question, help: "Counts state rules.", kinds: true as const, about, says,
  answers: [{ key: "req", label: "Requires disclosure", short: "require disclosure" }],
});

describe("K-1223: emerging topics and short acronyms", () => {
  it("accepts emerging topics when at least two questions are settled or lively with >=2 sampled states", () => {
    const plan: LawPlan = {
      name: "artificial intelligence",
      terms: ["ai", "artificial intelligence"],
      policies: [
        policy("deepfake", "Election deepfakes", "What rules apply to election deepfakes?"),
        policy("agency", "Agency governance", "What rules apply to state agency AI?"),
      ],
    };
    const emerging: Settled = {
      plan,
      looked: 10,
      reach: { deepfake: 3, agency: 2 },
      billsIn: 45,
      moving: {
        deepfake: { bills: 80, places: 30, enacted: 5, titles: [] },
        agency: { bills: 60, places: 22, enacted: 4, titles: [] },
      },
    };
    expect(isEnough(emerging)).toBe(true);
    expect(unbalanced(emerging)).toEqual([]);
    // Still refuses when emerging questions have only 0-1 sampled states with enacted law.
    expect(isEnough({ ...emerging, reach: { deepfake: 1, agency: 1 } })).toBe(false);
    // Still refuses when neither settled nor lively.
    expect(isEnough({ ...emerging, moving: { deepfake: { bills: 1, places: 1, enacted: 0, titles: [] }, agency: { bills: 1, places: 1, enacted: 0, titles: [] } } })).toBe(false);
  });

  it("preserves 2-letter acronyms like AI and EV in terms, about, and evidence matching", () => {
    const raw = JSON.stringify({
      name: "AI",
      terms: ["AI", "EV", "in", "of", "artificial intelligence"],
      policies: [
        {
          key: "a", label: "AI disclosure", question: "Must AI systems disclose?", help: "Counts AI disclosure rules.",
          scale: "kinds", about: ["AI", "EV"], says: ["disclose", "notice"],
          answers: [{ key: "yes", label: "Requires AI disclosure", short: "require AI disclosure" }],
          fits: [[1, "yes", "AI must disclose"]],
        },
        {
          key: "b", label: "AI audit", question: "Must AI systems be audited?", help: "Counts AI audits.",
          scale: "kinds", about: ["AI"], says: ["audit"],
          answers: [{ key: "yes", label: "Requires AI audit", short: "require AI audit" }],
          fits: [[2, "yes", "Annual AI audit"]],
        },
      ],
    });
    const parsed = parsePlan(raw, undefined, [
      { place: "CA", heading: "AI Systems", text: "Any operator of AI must disclose its use to consumers." },
      { place: "CO", heading: "Annual AI audit", text: "Every developer shall file a report with the state." },
    ], 2, ["CA", "CO"]);
    expect(parsed.kind).toBe("plan");
    if (parsed.kind !== "plan") return;
    // Keeps "ai" and "ev", drops stop words "in" and "of".
    expect(parsed.plan.terms).toEqual(["ai", "ev", "artificial intelligence"]);
    expect(parsed.plan.policies[0]!.about).toEqual(["ai", "ev"]);
    // Both the exact 3-word body fit and the 3-word heading fit count.
    expect(parsed.unmet).toBeUndefined();
    expect((parsed as Settled).reach).toEqual({ a: 1, b: 1 });
  });

  it("never merges unrelated questions with empty filtered vocabularies in pooled()", () => {
    const a = policy("q1", "AI", "What is it?");
    const b = policy("q2", "EV", "When is it?");
    const s1: Settled = { plan: { name: "x", terms: ["ai", "ev"], policies: [a] }, looked: 10, reach: { q1: 5 } };
    const s2: Settled = { plan: { name: "x", terms: ["ai", "ev"], policies: [b] }, looked: 10, reach: { q2: 5 } };
    expect(pooled(s2, s1).plan.policies.map((p) => p.key)).toEqual(["q2", "q1"]);
  });

  it("strips leaked prompt-placeholder help text from older stored comparisons", () => {
    const stored: StoredLaw = {
      key: "ai",
      plan: {
        name: "AI",
        terms: ["ai", "artificial intelligence"],
        policies: [{ ...policy("deepfake", "Deepfakes", "What rules apply?"), help: "One plain sentence on what is counted" }],
      },
      states: [],
      held: ["wa"],
    };
    expect(asPolicyTopic(stored).policies[0]!.help).toBe("");
  });
});
