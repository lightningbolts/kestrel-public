// K-1224 (decision 0992): question-subject scope checks, generic regulated-actor nouns, safe-harbor
// disclosure rules, and AI statutory synonyms.
import { describe, expect, it } from "vitest";
import { CONCEPTS } from "@/lib/topics/concepts";
import { interpretTopic } from "@/lib/topics/interpret";
import { asPolicyTopic, type StoredLaw } from "@/lib/topics/law/compare";
import { lawTopic } from "@/lib/topics/law/key";
import { readAnswers, readPrompt, type LawPlan } from "@/lib/topics/law/plan";
import { coversOf, standsIn } from "@/lib/topics/law/scope";

const answer = (key: string, label: string) => ({ key, label, short: `set ${label}` });

describe("K-1224: question subjects and generic actors in scope checks", () => {
  it("treats a rule covering the exact group named in the question as general (all)", () => {
    const plan: LawPlan = {
      name: "automated review",
      terms: ["automated review", "utilization review"],
      policies: [{
        key: "review",
        label: "Coverage review",
        question: "What restriction is placed on health insurers or utilization review organizations using automated review?",
        help: "Counts restrictions on utilization review organizations.",
        about: ["automated review"],
        answers: [answer("disclose", "Disclosure required"), answer("ban", "Denial prohibition")],
      }],
    };
    const law = {
      cite: "Stat. § 44-5443",
      heading: "Utilization review",
      body: "An automated review algorithm shall not be the sole basis of a utilization review agent's decision to deny health care services.",
    };
    const got = readAnswers(JSON.stringify({
      readings: [{
        policy: "review",
        answer: "ban",
        value: "not be the sole basis",
        cite: law.cite,
        quotes: ["not be the sole basis of a utilization review agent's decision to deny"],
        covers: "some",
        who: "utilization review agents",
        limit: "a utilization review agent's",
      }],
      none: [],
    }), plan, [law])!;
    expect(got.readings).toMatchObject([{ answer: "ban", scope: "all" }]);
  });

  it("never lets generic regulated-actor nouns like 'An operator' demote a statewide rule, while keeping owner vs operator distinct", () => {
    expect(standsIn("a livery", ["A livery shall pay"])).toBe(true);
    expect(coversOf({ covers: "some", who: "operators", limit: "An operator" }, ["An operator shall disclose"])).toEqual({ scope: "all" });
    expect(coversOf({ covers: "some", who: "drone owners", limit: "a drone owner" }, ["a drone owner shall register"], ["drone operators"])).toMatchObject({ scope: "some", who: "drone owners" });
    const plan: LawPlan = {
      name: "conversational bots",
      terms: ["conversational bot", "minor"],
      policies: [{
        key: "minors",
        label: "Minor access",
        question: "What requirement applies to conversational bot services accessible to minors?",
        help: "Excludes adult-only services.",
        about: ["conversational bot"],
        answers: [answer("disclose", "Human identity disclosure")],
      }],
    };
    const law = { cite: "Stat. § 86-1803", heading: "Minor accounts", body: "An operator shall clearly and conspicuously disclose to each minor account holder that they are interacting with a conversational bot." };
    const got = readAnswers(JSON.stringify({
      readings: [{
        policy: "minors",
        answer: "disclose",
        value: "clearly and conspicuously disclose",
        cite: law.cite,
        quotes: ["clearly and conspicuously disclose to each minor account holder"],
        covers: "some",
        who: "operators of conversational bot services",
        limit: "An operator",
      }],
      none: [],
    }), plan, [law])!;
    expect(got.readings).toMatchObject([{ answer: "disclose", scope: "all" }]);
    // Words in `help` ("Excludes adult-only services") must not promote an adult-only rule to all.
    const adult = readAnswers(JSON.stringify({
      readings: [{
        policy: "minors",
        answer: "disclose",
        value: "clearly and conspicuously disclose",
        cite: law.cite,
        quotes: ["clearly and conspicuously disclose to each minor account holder"],
        covers: "some",
        who: "adult-only services",
        limit: "adult-only services",
      }],
      none: [],
    }), plan, [{ ...law, body: `${law.body} Applies to adult-only services.` }])!;
    expect(adult.readings).toMatchObject([{ answer: "disclose", scope: "some", who: "adult-only services" }]);
  });

  it("still marks truly narrow trade rules as some when the question does not ask about that trade", () => {
    const plan: LawPlan = {
      name: "disclosure",
      terms: ["disclosure", "notice"],
      policies: [{
        key: "trade",
        label: "Consumer disclosure",
        question: "What disclosure requirement applies when businesses communicate with consumers?",
        help: "Counts general commercial disclosure rules.",
        about: ["disclosure"],
        answers: [answer("notice", "Clear and conspicuous notice")],
      }],
    };
    const law = { cite: "Stat. § 10", heading: "Clinics", body: "A health clinic shall provide clear and conspicuous notice before using automated tools." };
    const got = readAnswers(JSON.stringify({
      readings: [{
        policy: "trade",
        answer: "notice",
        value: "clear and conspicuous notice",
        cite: law.cite,
        quotes: ["health clinic shall provide clear and conspicuous notice"],
        covers: "some",
        who: "health clinics",
        limit: "A health clinic",
      }],
      none: [],
    }), plan, [law])!;
    expect(got.readings).toMatchObject([{ answer: "notice", scope: "some", who: "health clinics" }]);
  });

  it("tells models that a prohibition with a disclosure safe harbor requires disclosure, without naming any topic", () => {
    const plan: LawPlan = { name: "kites", terms: ["kite", "kites"], policies: [{ key: "a", label: "A", question: "Q?", help: "H.", answers: [answer("x", "Disclosure required")] }] };
    const { system } = readPrompt(plan, "Ohio", [{ cite: "§ 1", heading: null, body: "x" }], [], "kites");
    expect(system).toContain("prohibition that allows an act only if a disclosure, notice, consent or other step is given");
  });

  it("includes synthetic media and digital replica in the ai concept's headings and lawTopic while keeping terms <= 6", () => {
    const ai = CONCEPTS.find((c) => c.key === "ai")!;
    expect(ai.terms.length).toBeLessThanOrEqual(6);
    expect(ai.headings).toContain("synthetic media");
    expect(ai.headings).toContain("digital replica");
    const topic = lawTopic(interpretTopic("AI"));
    expect(topic.terms).toContain("synthetic media");
    expect(topic.terms).toContain("digital replica");
    expect(topic.meaning).toContain("synthetic media");
    expect(topic.meaning).toContain("digital replica");
  });

  it("treats l12 older comparisons as older (verified) rather than unchecked", () => {
    const stored: StoredLaw = {
      key: "kites",
      version: "l12",
      again: { read: [] },
      plan: { name: "kites", terms: ["kite", "kites"], policies: [{ key: "a", label: "A", question: "Q?", help: "H.", kinds: true, answers: [answer("x", "X")] }] },
      states: [{ abbr: "oh", readings: [{ policy: "a", answer: "x", value: "X", cite: "§ 1", quote: "is X" }], sections: 1, readOn: "2026-12-28", model: "m" }],
      held: ["oh"],
    };
    const topic = asPolicyTopic(stored, "2026-12-28");
    expect(topic.generated).toMatchObject({ older: true });
    expect(topic.generated?.unchecked).toBeUndefined();
  });
});
