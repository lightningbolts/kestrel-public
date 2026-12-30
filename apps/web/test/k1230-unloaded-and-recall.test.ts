// K-1230 (decision 0998): separate "Code not loaded" from "Not read yet", and broad-topic recall guidance.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { TopicPolicies } from "@/components/topics/TopicPolicies";
import { isBlank } from "@/lib/assistant/chart";
import { parseTopicAddress } from "@/lib/topics/address";
import { BLANK } from "@/lib/topics/blank";
import { asPolicyTopic, type StoredLaw } from "@/lib/topics/law/compare";
import { planPrompt, type LawPlan } from "@/lib/topics/law/plan";
import { blankOf, groups } from "@/lib/topics/policies";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => undefined }) }));

const PLAN: LawPlan = {
  name: "kites",
  terms: ["kite", "kites"],
  policies: [{
    key: "permit",
    label: "Permit",
    question: "Is a permit required to fly a kite?",
    help: "Counts permit rules.",
    kinds: true,
    answers: [{ key: "yes", label: "Permit required", short: "require a permit" }],
  }],
};

describe("K-1230: unloaded state codes vs unread held codes, and broad-topic recall", () => {
  it("separates states whose code is not held (unloaded) from held states not yet read (unread)", () => {
    const stored: StoredLaw = {
      key: "kites",
      version: "l14",
      plan: PLAN,
      held: ["ca", "co"],
      states: [{ abbr: "ca", readings: [{ policy: "permit", answer: "yes", value: "Permit required", cite: "§ 1", quote: "permit required" }], sections: 1, readOn: "2026-12-28", model: "m" }],
    };
    const topic = asPolicyTopic(stored, "2026-12-28");
    const [policy] = topic.policies;
    expect(blankOf(policy!, "co")).toBe("unread");
    expect(blankOf(policy!, "oh")).toBe("unloaded");
    expect(BLANK.unloaded).toBe("Code not loaded");
    expect(isBlank(BLANK.unloaded)).toBe(true);

    const states = [
      { abbr: "ca", name: "California" },
      { abbr: "co", name: "Colorado" },
      { abbr: "oh", name: "Ohio" },
    ];
    expect(groups(policy!, states).map((g) => [g.answer?.key ?? g.blank, g.states])).toEqual([
      ["yes", ["ca"]],
      ["unread", ["co"]],
      ["unloaded", ["oh"]],
    ]);

    const html = renderToStaticMarkup(createElement(TopicPolicies, { topic, addr: parseTopicAddress({ q: "kites" }) }));
    expect(html).toContain("Code not loaded");
    expect(html).toContain("Not read yet");
  });

  it("reminds the planner to include common statutory terms of art in says without naming any topic", () => {
    const { system } = planPrompt({ label: "kites" });
    expect(system).toContain("including common statutory terms of art that different states use for the same requirement");
  });
});
