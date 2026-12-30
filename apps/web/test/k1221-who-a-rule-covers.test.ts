// K-1221 (decision 0990): each answer says whom it covers and when it applies, its quote says it by
// itself, and its amount lies in its own range. A narrow, later, replaced or doubtful rule is shown and
// never stands for the whole state. Cross-question scope checks isolate states, and Look 3 settles scope
// disagreements deterministically.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { TopicPolicies } from "@/components/topics/TopicPolicies";
import { topicLaw } from "@/lib/assistant/topicLaw";
import { parseTopicAddress } from "@/lib/topics/address";
import { asPolicyTopic, type StoredLaw } from "@/lib/topics/law/compare";
import { LAW_VERSION, OLDER_LAW_VERSIONS, agreed, checkPrompt, readAnswers, readPrompt, secondSaid, thirdPrompt, thirdSaid, verdicts, type LawPlan, type LawReading, type Open } from "@/lib/topics/law/plan";
import { amountsIn, appliesOf, coversOf, offRange, rangeOf, spansIn, standing, standsIn, together } from "@/lib/topics/law/scope";
import { groups } from "@/lib/topics/policies";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => undefined }) }));

const TODAY = "2026-12-28";
const answer = (key: string, label: string) => ({ key, label, short: `set ${label}` });
const FEE = { key: "fee", label: "Fee", question: "What does a kayak permit cost?", help: "Counts the yearly fee.", answers: [answer("low", "$5.00 to $9.99"), answer("mid", "$10.00 to $19.99"), answer("high", "$20.00 or higher")] };
const VEST = { key: "vest", label: "Vests", question: "Who must wear a vest?", help: "Counts state law.", kinds: true as const, answers: [answer("all", "Every paddler"), answer("kids", "Children")] };
const PLAN: LawPlan = { name: "kayaks", terms: ["kayak", "paddle craft"], policies: [FEE, VEST] };
const LAW = { cite: "Stat. § 1", heading: "Permit fees", within: "Boating > Rental Liveries", body: "The yearly fee for a kayak permit is $12. A livery shall pay the fee before it rents a kayak. Beginning January 1, 2028, the yearly fee for a kayak permit is $25." };
const said = (o: object, law = LAW) => readAnswers(JSON.stringify({ readings: [{ policy: "fee", answer: "mid", value: "$12", cite: law.cite, quotes: ["fee for a kayak permit is $12"], ...o }], none: ["vest"] }), PLAN, [law])!;

describe("versioning", () => {
  it("bumps LAW_VERSION to l15 and keeps l13, l12, and l11 in OLDER_LAW_VERSIONS", () => {
    expect(LAW_VERSION).toBe("l15");
    expect(OLDER_LAW_VERSIONS.slice(0, 3)).toEqual(["l13", "l12", "l11"]);
  });
});

describe("whom a rule covers", () => {
  it("is kept with the law's own words for the limit, from the section or its place line", () => {
    expect(said({ covers: "some", who: "for liveries", limit: "A livery shall pay" }).readings).toMatchObject([{ scope: "some", who: "liveries", limit: "A livery shall pay" }]);
    expect(said({ covers: "some", who: "rental liveries", limit: "Rental Liveries" }).readings).toMatchObject([{ scope: "some", who: "rental liveries", limit: "Rental Liveries" }]);
    expect(said({ covers: "all" }).readings).toMatchObject([{ scope: "all" }]);
  });
  it("is not confirmed when no words show the limit, and the answer stays", () => {
    for (const o of [{ who: "schools", limit: "a school shall" }, { who: "liveries" }, { limit: "A livery shall pay" }, { who: "any person", limit: "A livery shall pay" }]) {
      const { readings } = said({ covers: "some", ...o });
      expect(readings).toMatchObject([{ answer: "mid", scope: "unsure" }]);
      expect(readings[0]).not.toHaveProperty("who");
    }
    // Words found in the law that say nothing of the group are not shown as its limit; the group must then stand there itself.
    expect(said({ covers: "some", who: "Livery owners", limit: "permit is $12" }).readings).toMatchObject([{ scope: "some", who: "livery owners" }]);
    expect(said({ covers: "some", who: "Livery owners", limit: "permit is $12" }).readings[0]).not.toHaveProperty("limit");
    expect(said({ covers: "some", who: "ferry captains", limit: "permit is $12" }).readings).toMatchObject([{ scope: "unsure" }]);
    // A name keeps its capital.
    expect(coversOf({ covers: "some", who: "Medicare clients", limit: "for Medicare clients" }, ["a rate for Medicare clients"])).toMatchObject({ who: "Medicare clients" });
    expect(coversOf({ covers: "some", who: "Ohio paddlers only", limit: "paddlers on a lake" }, ["paddlers on a lake"])).toMatchObject({ who: "Ohio paddlers" });
    expect(coversOf({ covers: "some", who: "Persons under 12", limit: "persons under 12" }, ["no persons under 12 may"])).toEqual({ scope: "some", who: "persons under 12", limit: "persons under 12" });
    expect(coversOf({ covers: "some", who: "Persons under 14", limit: "persons under 14" }, ["no persons under 12 may"])).toEqual({ scope: "unsure" });
    expect(coversOf({ covers: "some", who: "Persons renting kayaks", limit: "renting kayaks" }, ["renting kayaks"])).toMatchObject({ who: "persons renting kayaks" });
    // Words that hold nobody out show no limit.
    expect(standsIn("any person", ["any person may"])).toBe(false);
    expect(standsIn("liver", ["a livery"])).toBe(false);
  });
  it("is not narrowed by a date, nor by the very group the answer or the question's subject names", () => {
    const later = { answer: "high", value: "$25", quotes: ["Beginning January 1, 2028, the yearly fee for a kayak permit is $25"], covers: "some" };
    // A date says when, which is judged by itself, and nothing of whom.
    expect(said({ ...later, who: "permit holders", limit: "Beginning January 1, 2028" }).readings[0]).not.toHaveProperty("scope");
    const law = ["Children under 12 shall wear a vest", null];
    const kids = { covers: "some", who: "Children", limit: "Children under 12" };
    expect(coversOf(kids, law, ["Children only"])).toEqual({ scope: "all" });
    expect(coversOf({ ...kids, who: "children wearing vests" }, law, ["Children", "vest"])).toEqual({ scope: "all" });
    // Part of that group is still a part, and another group another.
    expect(coversOf({ ...kids, who: "children in clubs" }, law, ["Children only"])).toMatchObject({ scope: "some" });
    expect(coversOf(kids, law, ["Every paddler"])).toMatchObject({ scope: "some", who: "children" });
    // The question naming a group beside others is not enough: only its subject and the answer are asked.
    const vests = { ...PLAN, policies: [{ ...VEST, question: "Must all, or only children, wear a vest?" }] };
    const got = readAnswers(JSON.stringify({ readings: ["all", "kids"].map((answer) => ({ policy: "vest", answer, cite: "§ 2", quotes: ["Children under 12 shall wear a vest"], ...kids })), none: [] }), vests, [{ cite: "§ 2", heading: null, body: law[0]! }])!.readings;
    expect(got.map((x) => [x.answer, x.scope])).toEqual([["kids", "all"], ["all", "some"]]);
  });
  it("is left unstated by a reply without the new fields, which reads as it did", () => {
    expect(said({}).readings).toEqual([{ policy: "fee", answer: "mid", value: "$12", cite: LAW.cite, quote: "fee for a kayak permit is $12" }]);
    expect(coversOf({ covers: "maybe" }, [])).toEqual({});
  });
  it("needs two looks to say so, and is unsure where they differ", () => {
    const some = { scope: "some" as const, who: "liveries", limit: "a livery" };
    const [all, weak] = [{ scope: "all" as const }, { scope: "unsure" as const }];
    expect(together([some, some])).toEqual(some);
    expect(together([weak, some])).toEqual(some);
    expect(together([all, all])).toEqual(all);
    expect(together([some, all])).toEqual({ ...some, scope: "unsure" });
    expect(together([some, all, some])).toEqual(some);
    expect(together([some, all, all])).toEqual(all);
    // Any 1-vs-1 scope disagreement stays unsure so Look 3 settles it rather than counting it as general.
    expect(together([all, weak])).toEqual({ scope: "unsure" });
    expect(together([weak, all, weak])).toEqual(weak);
    // Only one look saw a limit: not quietly general. No limit by one, and silence by the other: unstated.
    expect(together([some, {}])).toMatchObject({ scope: "unsure" });
    expect(together([weak, weak])).toEqual({ scope: "unsure" });
    for (const none of [[], [{}, null], [all, undefined]]) expect(together(none)).toEqual({});
  });
  it("is asked of all three looks in words that name no topic, state or kind of law", () => {
    const { readings } = said({});
    const open: Open = { place: "Ohio", policy: FEE, section: LAW, first: ["mid"], second: [], words: "" };
    for (const { system } of [readPrompt(PLAN, "Ohio", [LAW], [], "x", TODAY), checkPrompt(PLAN, [{ place: "Ohio", readings, sections: [LAW] }], "x", TODAY), thirdPrompt([open], "x", TODAY)]) {
      expect(system).toContain('covers: "all" when');
      expect(system).toContain(`Today is ${TODAY}`);
      expect(system).not.toMatch(/solar|energy|covenant|artificial intelligence|\bAI\b|deepfake|chatbot|election|candidate|abortion|deposit|landlord|breach|\bwages?\b|texting|driver|homeschool|school|insur|apprentice|camera|sick leave|naloxone|drone|kayak|\bagency\b/i);
      expect(system).not.toMatch(/Alabama|California|Florida|Iowa|Texas|Virginia|Washington/);
    }
    // Without a date passed in, none is made up.
    expect(readPrompt(PLAN, "Ohio", [LAW]).system).not.toContain("Today is");
  });
});

describe("when a rule applies", () => {
  it("is read from named, ISO, numeric, and month-year dates in its own words", () => {
    expect(spansIn("From January 1, 2026, until January 1, 2027, the fee is $12. From January 1, 2027, it is $13.")).toEqual([{ from: "2026-01-01", until: "2027-01-01" }, { from: "2027-01-01" }]);
    expect(spansIn("effective March 5, 2020 through June 30, 2021")).toEqual([{ from: "2020-03-05", until: "2021-07-01" }]);
    expect(spansIn("effective 2028-07-01")).toEqual([{ from: "2028-07-01" }]);
    expect(spansIn("beginning 1/1/2028 through 12/31/2029")).toEqual([{ from: "2028-01-01", until: "2030-01-01" }]);
    expect(spansIn("beginning in July 2028 through December 2029")).toEqual([{ from: "2028-07-01", until: "2030-01-01" }]);
    // Strictly "after" is exclusive; "on and after" is inclusive.
    expect(spansIn("after January 1, 2028")).toEqual([{ from: "2028-01-02" }]);
    expect(spansIn("on and after January 1, 2028")).toEqual([{ from: "2028-01-01" }]);
    // A deadline is no start and no end.
    expect(spansIn("shall report no later than January 1, 2030")).toEqual([]);
  });
  it("is judged on the day it is given, never on a year written in the code", () => {
    const later = [{ from: "2028-01-01" }];
    expect(standing(later, TODAY)).toEqual({ from: "2028-01-01" });
    expect(standing(later, "2028-01-01")).toEqual({ now: true });
    expect(standing([{ from: "2020-01-01", until: "2021-01-01" }], TODAY)).toEqual({ until: "2021-01-01" });
    expect(standing([{ from: "2020-01-01", until: "2021-01-01" }, { from: "2021-01-01" }], TODAY)).toEqual({ now: true });
    expect(standing(undefined, TODAY)).toEqual({ now: true });
  });
  it("is kept with the reading, from its quote or from other words found in the section", () => {
    expect(said({ answer: "high", value: "$25", quotes: ["Beginning January 1, 2028, the yearly fee for a kayak permit is $25"] }).readings).toMatchObject([{ dates: [{ from: "2028-01-01" }] }]);
    expect(said({ answer: "high", value: "$25", quotes: ["the yearly fee for a kayak permit is $25"], when: "Beginning January 1, 2028" }).readings).toMatchObject([{ dates: [{ from: "2028-01-01" }] }]);
    expect(said({ when: "Beginning January 1, 2031" }).readings[0]).not.toHaveProperty("dates");
  });
  it("knows an amount that the law changes by a formula, and merges separate start and end dates", () => {
    expect(appliesOf(["the fee is $12"], "adjusted annually for inflation", true)).toEqual({ adjusts: true });
    expect(appliesOf(["the fee is $12"], "adjusted annually for inflation", false)).toEqual({});
    expect(appliesOf(["the fee is $12 each year"], null, true)).toEqual({});
    expect(appliesOf(["Effective January 1, 2026, the fee is $12"], "Expires December 31, 2026", false)).toEqual({ dates: [{ from: "2026-01-01", until: "2026-12-31" }] });
    expect(standing(appliesOf(["Effective January 1, 2026, the fee is $12"], "Expires December 31, 2026", false).dates, "2027-01-01")).toEqual({ until: "2026-12-31" });
  });
});

describe("an amount in its answer's range", () => {
  it("is read from figures and compound spelled words", () => {
    expect(amountsIn("fifteen dollars ($15)", "$").map((a) => a.n)).toEqual([15, 15]);
    expect(amountsIn("six dollars and fifteen cents, $1,250.50 or one hundred dollars", "$").map((a) => a.n)).toEqual([6.15, 1250.5, 100]);
    expect(amountsIn("two hundred fifty dollars or one thousand five hundred dollars", "$").map((a) => a.n)).toEqual([250, 1500]);
    expect(amountsIn("twenty-five percent or 10%", "%").map((a) => a.n)).toEqual([25, 10]);
  });
  it("knows only ranges a label states for certain", () => {
    expect(rangeOf("$5.00 to $9.99 per day")).toMatchObject({ low: 5, high: 9.99, per: "day" });
    expect(rangeOf("$1,000 to $2,000")).toMatchObject({ unit: "$", low: 1000, high: 2000 });
    expect(offRange("$1,000 to $2,000", "$500", ["a fee of $500"])).toBe("range");
    expect(rangeOf("Under $100")).toMatchObject({ high: 100, inHigh: false });
    expect(rangeOf("$20.00 or higher per hour")).toMatchObject({ low: 20, high: Infinity });
    expect(rangeOf("5 to 10%")).toMatchObject({ unit: "%", low: 5, high: 10 });
    for (const label of ["$25", "Fee set by the board", "3 to 5 days"]) expect(rangeOf(label)).toBeNull();
  });
  it("is refused only where one clear amount of the same unit is outside", () => {
    expect(offRange("$5.01 to $9.99", "$5.00", ["the fee is $5.00"])).toBe("range");
    expect(offRange("$5.01 to $9.99", "$5.01 to $9.99", ["the fee is five dollars"])).toBe("range");
    expect(offRange("$5 to $10", "x", ["a fee of two hundred fifty dollars"])).toBe("range");
    expect(offRange("Under $100", "$100", ["a fee of $100"])).toBe("range");
    for (const [label, value, quote] of [["$5.00 to $9.99", "$5", "a fee of $5"], ["$5 to $10", "x", "a fee of $3, or $7 for two"], ["$5 to $10 per day", "$50 per week", "$50 per week"], ["$5 to $10", "20 percent", "20 percent of $6"], ["$5 to $10", "x", "a fee up to $50"], ["$25", "$50", "a fee of $50"]]) expect(offRange(label!, value!, [quote!]), quote).toBeNull();
  });
  it("cannot be shown by words that name no amount", () => {
    expect(offRange("$5 to $10", "$5 to $10", ["the rate set under paragraph (c) beginning January 1, 2018"])).toBe("says");
    expect(offRange("$5 to $10", "$5 to $10", ["increased under paragraphs (a) and (b) by (1) five percent, rounded to the nearest cent"])).toBe("says");
    expect(offRange("Set by the board", "x", ["the board sets it"])).toBeNull();
  });
  it("is refused where every amount lies on one side, a floor or the word minimum with it, and not where they span it", () => {
    expect(offRange("$5.01 to $9.99", "x", ["the minimum fee is at least $4 as of April 1, 2007, and $5 as of January 1, 2008"])).toBe("range");
    expect(offRange("$5 to $10", "x", ["a fee of at least $3 and not more than $50"])).toBeNull();
    expect(offRange("$5 to $10", "x", ["a fee not to exceed $50"])).toBeNull();
    expect(offRange("$20 or higher", "x", ["a fee not to exceed $5"])).toBe("range");
  });
  it("fails the reading, which is asked again with the reason", () => {
    const { readings, failed } = said({ answer: "low" });
    expect(readings).toEqual([]);
    expect(failed).toEqual([{ policy: "fee", why: "range" }]);
    expect(readPrompt(PLAN, "Ohio", [LAW], failed).user).toContain("outside the range");
  });
});

describe("a quote that says it", () => {
  const look = (answers: unknown) => secondSaid(JSON.stringify({ checks: [{ item: 1, answers }] }), [{ place: "Ohio", policy: FEE, section: LAW }])[0]!;
  it("is judged by the second look, answer by answer", () => {
    expect(look([{ answer: "mid", says: "yes", covers: "all" }, { answer: "high", says: "no" }])).toEqual({ answers: ["mid", "high"], unsaid: ["high"], covers: { mid: { scope: "all" }, high: {} } });
    expect(look([{ answer: "mid", covers: "some", who: "liveries", limit: "A livery shall" }]).covers.mid).toMatchObject({ scope: "some", who: "liveries" });
  });
  it("counts as now when it is not judged, in the old form of a reply too", () => {
    expect(look(["mid"])).toEqual({ answers: ["mid"], unsaid: [], covers: { mid: {} } });
    expect(verdicts('{"checks": [{"item": 1, "answers": [{"answer": "mid"}]}]}', [FEE])).toEqual([["mid"]]);
    expect(secondSaid("no", [{ place: "Ohio", policy: FEE, section: LAW }])).toEqual([null]);
  });
  it("propagates a narrow section within the same state only, never across batched states with the same cite", () => {
    const narrow = { item: 1, binds: "a livery that rents kayaks", answers: [{ answer: "mid", covers: "some", who: "liveries", limit: "A livery shall" }] };
    const next = (binds: string | undefined, place = "Ohio", section = LAW) =>
      secondSaid(JSON.stringify({ checks: [narrow, { item: 2, binds, answers: [{ answer: "all", covers: "all" }] }] }), [
        { place: "Ohio", policy: FEE, section: LAW },
        { place, policy: VEST, section },
      ])[1]!.covers.all;
    expect(next("Livery; Boating")).toEqual({ scope: "some", who: "liveries", limit: "A livery shall" });
    // Different state sharing the same bare cite string must never be contaminated.
    expect(next("Livery; Boating", "Iowa", LAW)).toEqual({ scope: "all" });
    // A section may hold a general rule and a narrow one: who it binds under this question decides.
    expect(next("every paddler")).toEqual({ scope: "all" });
    expect(next(undefined)).toEqual({ scope: "all" });
    expect(next("Livery; Boating", "Ohio", { ...LAW, cite: "Stat. § 2" })).toEqual({ scope: "all" });
  });
  it("gives the third look's reach and dates the same proof", () => {
    const open: Open = { place: "Ohio", policy: FEE, section: LAW, first: ["high"], second: [], words: "" };
    const [third] = thirdSaid(JSON.stringify({ items: [{ item: 1, same: "yes", answers: [{ answer: "high", quotes: ["Beginning January 1, 2028, the yearly fee for a kayak permit is $25"], states: "yes", covers: "some", who: "liveries", limit: "Rental Liveries" }] }] }), [open]);
    expect(third!.readings).toMatchObject([{ answer: "high", scope: "some", who: "liveries", dates: [{ from: "2028-01-01" }] }]);
  });
});

const r = (o: Partial<LawReading>): LawReading => ({ policy: "fee", answer: "mid", value: "$12", cite: "§ 1", quote: "is $12", ...o });
const some = (who: string, o: Partial<LawReading> = {}) => r({ scope: "some", who, limit: who, ...o });

describe("hours and days", () => {
  const upTo = "Up to 24 hours per year";
  it("are held to the answer by the same period only", () => {
    expect(rangeOf(upTo)).toMatchObject({ unit: "hour", high: 24, per: "year" });
    expect(rangeOf("3 to 5 days per year")).toMatchObject({ unit: "day", low: 3, high: 5 });
    expect(offRange(upTo, upTo, ["up to a maximum of forty hours per year"])).toBe("range");
    expect(offRange(upTo, upTo, ["a minimum of 40 hours of leave during a 12-month period"])).toBe("range");
    expect(offRange("More than 48 hours per year", "", ["not more than 24 hours in each year"])).toBe("range");
    expect(offRange(upTo, upTo, ["16 hours each year"])).toBeNull();
  });
  it("say nothing by a shift, a deadline or another period", () => {
    for (const quote of ["one hour for every 30 hours worked in a year", "no shift over 40 hours a week", "within 40 days of the request", "who works 40 hours. Each year the employer"]) expect(offRange(upTo, upTo, [quote]), quote).toBeNull();
    expect(offRange("Within 30 days", "", ["within 45 days"])).toBeNull();
  });
  it("are not shown by a rate of earning alone", () => {
    expect(offRange(upTo, upTo, ["one hour for each thirty hours worked by an employee"])).toBe("says");
    expect(offRange(upTo, upTo, ["one hour for every 87 hours worked, not to exceed 3 days per calendar year"])).toBeNull();
  });
  it("and a cap above a label that is itself a cap is out of it", () => {
    expect(offRange("Up to $500", "", ["a fine of not more than $1,000"])).toBe("range");
    expect(offRange("$500 to $900", "", ["a fine of not more than $1,000"])).toBeNull();
  });
});

describe("choosing", () => {
  it("prefers the general rule to a narrow one with the same answer, and keeps both", () => {
    const [narrow, general] = [some("liveries", { cite: "§ 9" }), r({ scope: "all", cite: "§ 2" })];
    expect(agreed(FEE, [narrow, general], TODAY)).toEqual([general, narrow]);
    // A rule known to be general comes before one nobody spoke of, and that before a doubtful one.
    const [unstated, unsure] = [r({ cite: "§ 3" }), r({ scope: "unsure", cite: "§ 4" })];
    expect(agreed(FEE, [unsure, unstated, general], TODAY)).toEqual([general]);
  });
  it("lets no narrow or later rule set the step of a scale", () => {
    const steps = { ...FEE, answers: [answer("some", "Part of it"), answer("most", "Most of it"), answer("full", "The whole")] };
    const got = agreed(steps, [r({ answer: "some", scope: "all" }), some("liveries", { answer: "full", cite: "§ 9" }), r({ answer: "most", dates: [{ from: "2028-01-01" }], cite: "§ 5" })], TODAY);
    expect(got.map((x) => [x.answer, x.cite])).toEqual([["some", "§ 1"], ["most", "§ 5"], ["full", "§ 9"]]);
  });
  it("keeps one narrow rule for each group and answer, and preserves distinct effective-date phases", () => {
    expect(agreed(FEE, [some("liveries"), some("Liveries", { cite: "§ 8" }), some("clubs", { cite: "§ 9" })], TODAY).map((x) => x.cite)).toEqual(["§ 1", "§ 9"]);
    const phases = [
      r({ answer: "high", value: "$22", cite: "§ 1", dates: [{ from: "2028-01-01", until: "2029-01-01" }] }),
      r({ answer: "high", value: "$25", cite: "§ 1", dates: [{ from: "2029-01-01" }] }),
    ];
    expect(agreed(FEE, phases, TODAY)).toHaveLength(2);
  });
  it("does not let a valid narrow reading suppress retrying a failed general reading", () => {
    const both = readAnswers(JSON.stringify({
      readings: [
        { policy: "fee", answer: "mid", value: "$12", cite: LAW.cite, quotes: ["fee for a kayak permit is $12"], covers: "some", who: "liveries", limit: "A livery shall pay" },
        { policy: "fee", answer: "low", value: "$12", cite: LAW.cite, quotes: ["fee for a kayak permit is $12"], covers: "all" },
      ],
      none: ["vest"],
    }), PLAN, [LAW])!;
    expect(both.readings).toHaveLength(1);
    expect(both.failed).toEqual([{ policy: "fee", why: "range" }]);
  });
  it("marks l11 older comparisons accurately as older rather than unchecked", () => {
    const l11: StoredLaw = { ...stored([state("oh", [r({})])]), version: "l11", again: { read: [] } };
    const topic = asPolicyTopic(l11, TODAY);
    expect(topic.generated).toMatchObject({ older: true });
    expect(topic.generated?.unchecked).toBeUndefined();
    expect(text(draw(l11, TODAY))).toContain("does not yet separate narrow or future rules");
  });
});

const PLACES = [["oh", "Ohio"], ["ia", "Iowa"], ["tx", "Texas"], ["ut", "Utah"], ["wa", "Washington"]].map(([abbr, name]) => ({ abbr: abbr!, name: name! }));
const state = (abbr: string, readings: LawReading[], gaps: StoredLaw["states"][number]["gaps"] = {}) => ({ abbr, readings, gaps, sections: 1, readOn: TODAY, model: "m-1" });
const stored = (states: StoredLaw["states"], plan: LawPlan = PLAN): StoredLaw => ({ key: "kayaks", plan, held: PLACES.map((p) => p.abbr), states });
const draw = (law: StoredLaw, today = TODAY, sp: object = {}) => renderToStaticMarkup(createElement(TopicPolicies, { topic: asPolicyTopic(law, today), addr: parseTopicAddress({ q: "kayaks", ...sp }) }));
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/&quot;/g, '"').replace(/\s+/g, " ").replace(/ ([.;:,])/g, "$1");

describe("counting and drawing", () => {
  const law = stored([
    state("oh", [r({ scope: "all" }), some("liveries", { answer: "high", value: "$25", cite: "§ 9", quote: "a livery pays $25" })]),
    state("ia", [some("clubs", { cite: "§ 7" })], { fee: { why: "none" } }),
    state("tx", [r({}), r({ answer: "high", value: "$25", cite: "§ 5", dates: [{ from: "2028-01-01" }] })]),
    state("ut", [r({ scope: "unsure", who: "clubs", cite: "§ 6" })], { fee: { why: "none" } }),
  ]);
  it("gives a state only the color of its general rule in force", () => {
    const [fee] = asPolicyTopic(law, TODAY).policies;
    expect(fee!.readings.map((x) => [x.abbr, x.answer])).toEqual([["oh", "mid"], ["tx", "mid"]]);
    expect(groups(fee!, PLACES).map((g) => [g.answer?.key ?? g.blank, g.states])).toEqual([["mid", ["oh", "tx"]], ["doubtful", ["ut"]], ["narrow", ["ia"]], ["unread", ["wa"]]]);
    // On the day the later rule starts, it counts, with nothing stored anew.
    expect(asPolicyTopic(law, "2028-01-01").policies[0]!.readings.find((x) => x.abbr === "tx")!.each!.map((e) => e.answer)).toEqual(["mid", "high"]);
  });
  it("shows the general rule first, then the others, each with whom or when", () => {
    const page = text(draw(law, TODAY, { state: "oh" }));
    expect(page).toContain("2 states set $10.00 to $19.99.");
    expect(page).toContain("2 of the 4 states read have an answer");
    expect(page).toMatch(/\$12 § 1 For liveries: \$25 § 9/);
    // In the state's own panel each rule stands right above its own words.
    expect(page).toMatch(/\$12 § 1 [^$]*\$12 For liveries: \$25 § 9 a livery pays \$25/);
    expect(page).toMatch(/No general rule found 1 Iowa For clubs: \$12/);
    expect(page).toContain("From Jan 1, 2028: $25");
    expect(page).toMatch(/Not confirmed that it covers all 1 Utah May cover only clubs: \$12/);
  });
  it("leaves narrow rules out of the overall score", () => {
    const plan: LawPlan = { ...PLAN, policies: [FEE, { ...FEE, key: "tax" }], overall: { question: "Where is it dearest?", help: "More costs more.", answers: [answer("lo", "Low"), answer("hi", "High")] } };
    const both = (x: Partial<LawReading>) => [r({ answer: "low", ...x }), r({ policy: "tax", answer: "low", ...x })];
    const dear = [some("clubs", { answer: "high" }), some("clubs", { policy: "tax", answer: "high" })];
    const { policies } = asPolicyTopic(stored([state("oh", [...both({}), ...dear]), state("ia", dear)], plan), TODAY);
    expect(policies[0]).toMatchObject({ key: "overall", readings: [{ abbr: "oh", answer: "lo" }] });
    expect(policies[0]!.readings).toHaveLength(1);
  });
  it("says that the law changes an amount, and counts it only where a rise stays in the answer", () => {
    const page = (o: Partial<LawReading>) => asPolicyTopic(stored([state("oh", [r({ adjusts: true, ...o })])]), TODAY).policies[0]!;
    expect(page({ answer: "high", value: "$25" }).readings).toMatchObject([{ answer: "high", note: expect.stringContaining("adjusts") }]);
    expect(page({}).readings).toEqual([]);
    expect(page({}).others!.oh).toMatchObject([{ lead: expect.stringContaining("adjusts") }]);
  });
  it("labels a rule that was replaced with the day it ended", () => {
    expect(text(draw(stored([state("oh", [r({ dates: [{ from: "2020-01-01", until: "2021-01-01" }] })])])))).toMatch(/No rule in force found 1 Ohio Until Jan 1, 2021: \$12/);
  });
  it("still says what was not confirmed beside a narrow rule", () => {
    const page = text(draw(stored([state("oh", [some("clubs")], { fee: { why: "unsettled", cite: "§ 3", maybe: ["high"] } })])));
    expect(page).toMatch(/Unconfirmed 1 Ohio Possibly: \$20\.00 or higher For clubs: \$12/);
  });
  it("is told to the assistant the same way", () => {
    const got = topicLaw({ topic: "kayaks", policy: "fee" }, "https://kestrel.test", asPolicyTopic(law, TODAY)) as { rows: Record<string, unknown>[]; states_with_an_answer: number; must_tell_the_reader: string };
    const row = (s: string) => got.rows.find((x) => x.state === s)!;
    expect(got.states_with_an_answer).toBe(2);
    expect(row("Ohio")).toMatchObject({ answer: "$10.00 to $19.99", other_rules: ["For liveries: $25 (§ 9)"] });
    expect(row("Iowa")).toMatchObject({ answer: "No general rule found", detail: null, other_rules: ["For clubs: $12 (§ 7)"] });
    expect(got.must_tell_the_reader).toContain("other_rules");
  });
});

describe("a comparison stored without the new fields", () => {
  it("is drawn and told as it was", () => {
    const old = stored([state("oh", [r({}), r({ policy: "vest", answer: "all", value: "Every paddler" })]), state("ia", [r({ answer: "low", value: "$6", note: "Since 2020" }), r({ answer: "high", value: "$25", cite: "§ 2" })], { vest: { why: "unsettled", cite: "§ 3", maybe: ["kids"] } }), state("tx", [], { fee: { why: "nothing" }, vest: { why: "none" } })]);
    const topic = asPolicyTopic(old, TODAY);
    expect(topic).toEqual(asPolicyTopic(old, "2099-01-01"));
    expect(topic.policies[0]).toEqual({
      key: "fee", label: "Fee", question: FEE.question, help: FEE.help,
      answers: [{ ...FEE.answers[0], shade: "s1" }, { ...FEE.answers[1], shade: "s2" }, { ...FEE.answers[2], shade: "s4" }, { key: "several", label: "Depends on the case", short: "set more than one, by the case", shade: "k5" }],
      readings: [
        { abbr: "oh", answer: "mid", value: "$12", cite: "§ 1", from: "code", quote: "is $12" },
        { abbr: "ia", answer: "several", value: "$5.00 to $9.99; $20.00 or higher", cite: "§ 1", from: "code", quote: "is $12", each: [{ answer: "low", label: "$5.00 to $9.99", value: "$6", cite: "§ 1", quote: "is $12" }, { answer: "high", label: "$20.00 or higher", value: "$25", cite: "§ 2", quote: "is $12" }] },
      ],
      notFound: ["tx"], unloaded: expect.arrayContaining(["al", "ca"]), why: { tx: { why: "nothing" } },
    });
    const page = text(draw(old));
    expect(page).not.toMatch(/general rule|For |May cover|in force found/);
    const told = topicLaw({ topic: "kayaks", policy: "fee" }, "https://kestrel.test", topic) as { rows: Record<string, unknown>[]; must_tell_the_reader: string };
    expect(told.rows.every((x) => !("other_rules" in x))).toBe(true);
    expect(told.must_tell_the_reader).not.toContain("other_rules");
  });
});
