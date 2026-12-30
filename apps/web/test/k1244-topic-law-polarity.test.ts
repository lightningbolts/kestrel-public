// K-1244 (decision 1008): polarity guards across topic-law planning and all three reading passes,
// Look 2 `opposite` rejection in secondSaid(), l15 bump retiring l14, and excluding Congress from
// state-map bins in TopicMap.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { TopicMap } from "@/components/topics/TopicMap";
import { parseTopicAddress } from "@/lib/topics/address";
import {
  LAW_VERSION,
  OLDER_LAW_VERSIONS,
  checkPrompt,
  planPrompt,
  readAnswers,
  readPrompt,
  secondSaid,
  settlePrompt,
  settled,
  thirdPrompt,
  thirdSaid,
  type Evidence,
  type LawPlan,
  type Open,
} from "@/lib/topics/law/plan";

const answer = (key: string, label: string) => ({ key, label, short: `set ${label}` });
const POLICY = {
  key: "coop",
  label: "Local rules",
  question: "What restriction does the state place on local bodies regarding a practice?",
  help: "Counts state rules on local bodies.",
  kinds: true as const,
  answers: [
    answer("ban-local-limits", "Bars local limits on the practice"),
    answer("bar-practice", "Bars local bodies from the practice"),
  ],
};
const PLAN: LawPlan = { name: "local practices", terms: ["local body", "practice"], policies: [POLICY] };
const LAW = {
  cite: "Code § 10.1",
  heading: "Restrictions on local bodies",
  body: "A state or local body may not engage in the practice or provide information to assist it, except as required by law.",
};
const NOTHING: Evidence = { counts: [], names: [], passages: [], held: 42, tried: PLAN };

describe("K-1244: topic-law polarity verification", () => {
  it("bumps LAW_VERSION to l15 and excludes l14 from OLDER_LAW_VERSIONS", () => {
    expect(LAW_VERSION).toBe("l15");
    expect(OLDER_LAW_VERSIONS).not.toContain("l14");
    expect(OLDER_LAW_VERSIONS.slice(0, 3)).toEqual(["l13", "l12", "l11"]);
  });

  it("instructs planning, settling, and all three reading passes to check legal direction in topic-agnostic terms", () => {
    const { readings } = readAnswers(
      JSON.stringify({
        readings: [{ policy: "coop", answer: "ban-local-limits", value: "may not engage", cite: LAW.cite, quotes: ["A state or local body may not engage in the practice"] }],
        none: [],
      }),
      PLAN,
      [LAW],
    )!;
    const open: Open = { place: "Ohio", policy: POLICY, section: LAW, first: ["ban-local-limits"], second: [], words: "may not engage" };

    const plan = planPrompt({ label: "x" }).system;
    const settle = settlePrompt({ label: "x" }, PLAN, { ...NOTHING, passages: [{ place: "Ohio", cite: LAW.cite, heading: LAW.heading, text: LAW.body }] }).system;
    const read = readPrompt(PLAN, "Ohio", [LAW]).system;
    const check = checkPrompt(PLAN, [{ place: "Ohio", readings, sections: [LAW] }]).system;
    const third = thirdPrompt([open], "x").system;

    expect(plan).toContain("opposite directions");
    expect(plan).toContain("double-negative");
    expect(settle).toContain("Check the direction of each passage's rule");
    for (const s of [read, check, third]) {
      expect(s).toContain("Check the direction of the rule");
    }
    expect(check).toContain('"says": "yes, opposite, or other"');
    expect(check).toContain("opposite when it states the reverse direction");

    // Must remain completely topic- and state-agnostic.
    for (const s of [plan, settle, read, check, third]) {
      expect(s).not.toMatch(/immigration|sanctuary|detainer|deport|noncitizen|refugee|asylum/i);
      expect(s).not.toMatch(/Alabama|California|Florida|Iowa|Texas|Virginia|Washington/);
    }
  });

  it("drops answers flagged as opposite in Look 2 and marks other/no as unsaid", () => {
    const check = (answers: unknown) =>
      secondSaid(JSON.stringify({ checks: [{ item: 1, answers }] }), [{ place: "Ohio", policy: POLICY, section: LAW }])[0]!;

    // Opposite polarity is removed from Look 2's verdict altogether.
    expect(check([{ answer: "ban-local-limits", says: "opposite", covers: "all" }])).toEqual({
      answers: [],
      unsaid: [],
      covers: {},
    });

    // If Look 2 returns one opposite and one valid match, only the valid match stays.
    expect(
      check([
        { answer: "ban-local-limits", says: "opposite", covers: "all" },
        { answer: "bar-practice", says: "yes", covers: "all" },
      ]),
    ).toEqual({
      answers: ["bar-practice"],
      unsaid: [],
      covers: { "bar-practice": { scope: "all" } },
    });

    // "other" and "no" stay in answers but are marked unsaid so they route to Look 3.
    expect(check([{ answer: "ban-local-limits", says: "other" }])).toEqual({
      answers: ["ban-local-limits"],
      unsaid: ["ban-local-limits"],
      covers: { "ban-local-limits": {} },
    });
    expect(check([{ answer: "ban-local-limits", says: "no" }])).toEqual({
      answers: ["ban-local-limits"],
      unsaid: ["ban-local-limits"],
      covers: { "ban-local-limits": {} },
    });
  });

  it("settles cleanly as none when Look 2 flags opposite and Look 3 also rejects", () => {
    const second = secondSaid(
      JSON.stringify({ checks: [{ item: 1, answers: [{ answer: "ban-local-limits", says: "opposite" }] }] }),
      [{ place: "Ohio", policy: POLICY, section: LAW }],
    )[0]!;
    const open: Open = {
      place: "Ohio",
      policy: POLICY,
      section: LAW,
      first: ["ban-local-limits"],
      second: second.answers,
      words: "A state or local body may not engage in the practice",
    };
    const [third] = thirdSaid(
      JSON.stringify({
        items: [{
          item: 1,
          same: "yes",
          answers: [{ answer: "ban-local-limits", quotes: ["A state or local body may not engage in the practice"], states: "opposite" }],
        }],
      }),
      [open],
    );
    expect(settled(open, third!)).toBe("none");
  });
});

describe("K-1244: TopicMap excludes Congress from state-map quartile bins", () => {
  it("computes legend ranges from states only even when Congress has a much larger count", () => {
    const html = renderToStaticMarkup(
      createElement(TopicMap, {
        totalBills: 2000,
        addr: parseTopicAddress({ q: "immigration" }),
        rows: [
          { abbr: "us", name: "United States", kind: "federal", total: 1731 },
          { abbr: "ny", name: "New York", kind: "state", total: 222 },
          { abbr: "nj", name: "New Jersey", kind: "state", total: 187 },
          { abbr: "wa", name: "Washington", kind: "state", total: 21 },
          { abbr: "tx", name: "Texas", kind: "state", total: 50 },
        ],
      }),
    );
    // Congress is still linked above the map, but the state legend max is 222, not 1,731.
    expect(html).toContain("Congress: 1,731 bills");
    expect(html).toContain("222");
    expect(html).not.toContain("to 1,731");
  });
});
