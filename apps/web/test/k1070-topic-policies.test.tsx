// K-1070 (decision 0934): a topic compared by what each state's law says. The readings' shape, the
// groups and their counts, and the section as the page draws it.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }), usePathname: () => "/dashboards/topics", useSearchParams: () => new URLSearchParams() }));

import { TopicPolicies } from "@/components/topics/TopicPolicies";
import { parseTopicAddress, topicHref } from "@/lib/topics/address";
import { interpretTopic } from "@/lib/topics/interpret";
import { groups, policyTopic, sameOnAll, stateAnswer } from "@/lib/topics/policies";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";

const STATES = Object.entries(TOPIC_PLACES).filter(([a]) => a !== "us" && a !== "pr").map(([abbr, name]) => ({ abbr, name }));
const topic = policyTopic(interpretTopic("abortion").parts)!;
const limit = topic.policies[0]!;
const page = (sp: Record<string, string>) => renderToStaticMarkup(<TopicPolicies topic={topic} addr={parseTopicAddress({ q: "abortion", ...sp })} />);

describe("the readings", () => {
  it.each(topic.policies.map((p) => [p.key, p] as const))("%s: one reading a state, each with a known answer and a source", (_, p) => {
    const seen = p.readings.map((r) => r.abbr);
    expect(new Set(seen).size).toBe(seen.length);
    expect((p.noneFound ?? []).filter((a) => seen.includes(a))).toEqual([]);
    for (const a of [...seen, ...(p.noneFound ?? [])]) expect(STATES.some((s) => s.abbr === a), a).toBe(true);
    for (const r of p.readings) {
      expect(p.answers.some((a) => a.key === r.answer), `${r.abbr} ${r.answer}`).toBe(true);
      expect(r.cite, r.abbr).not.toBe("");
      // A section Kestrel holds or a state's own page is quoted; any other source is linked by name.
      if (r.from === "code" || r.from === "official") expect(r.quote, r.abbr).toBeTruthy();
      if (r.from === "official" || r.from === "court") expect(r.url, r.abbr).toMatch(/^https:\/\//);
    }
    // Each answer has its own shade, in order, so darker always means more restrictive.
    expect(p.answers.map((a) => a.shade)).toEqual(["none", "s1", "s2", "s3", "s4"]);
  });

  it("covers every state on when abortion is banned, and never counts an unread law as no rule", () => {
    expect(groups(limit, STATES).map((g) => [g.answer?.key ?? null, g.states.length])).toEqual([["ban", 13], ["early", 6], ["mid", 3], ["viable", 20], ["none", 9]]);
    const wait = groups(topic.policies[1]!, STATES);
    expect(wait.flatMap((g) => g.states)).toHaveLength(STATES.length);
    expect(wait.at(-1)!.answer).toBeNull();
    expect(wait.at(-1)!.states).toContain("ga");
    expect(stateAnswer(topic.policies[1]!, "wa").answer!.key).toBe("none");
  });

  it("names the states that agree on every policy, and none for a state not fully read", () => {
    const all = STATES.map((s) => s.abbr);
    for (const other of sameOnAll(topic, "nm", all)) expect(sameOnAll(topic, other, all)).toContain("nm");
    expect(sameOnAll(topic, "nm", all)).toContain("vt");
    // Oregon asks for a parent's consent under age 15 (ORS 109.640), and Vermont has no such rule.
    expect(sameOnAll(topic, "or", all)).not.toContain("vt");
    expect(sameOnAll(topic, "ga", all)).toEqual([]);
  });
});

describe("a rule a court struck down, or that a parent need not meet (K-1192)", () => {
  it("is shown with its section, not as no rule found", () => {
    const minors = topic.policies.find((p) => p.key === "minors")!;
    for (const abbr of ["mn", "nj", "or"]) expect(stateAnswer(minors, abbr).answer!.key, abbr).toBe("eased");
  });
});

describe("which searches have it", () => {
  it("one topic whose law was read, and nothing else", () => {
    expect(policyTopic(interpretTopic("reproductive rights").parts)?.concept).toBe("abortion");
    expect(policyTopic(interpretTopic("energy").parts)).toBeNull();
    expect(policyTopic(interpretTopic("abortion and immigration").parts)).toBeNull();
  });

  it("keeps the policy in the address, and drops one the topic does not have", () => {
    const addr = parseTopicAddress({ q: "abortion", policy: "wait" });
    expect(topicHref(addr, { state: "wa" })).toContain("policy=wait");
    expect(topicHref(addr, { q: "energy", policy: null })).not.toContain("policy");
    // Any other topic's policies are known only to its stored law (K-1082), so a well-formed key is kept
    // and the page shows the topic's first policy when it holds no such key.
    expect(parseTopicAddress({ q: "energy", policy: "wait" }).policy).toBe("wait");
    expect(parseTopicAddress({ q: "energy", policy: "no such key!" }).policy).toBeNull();
    expect(parseTopicAddress({ q: "abortion", policy: "nope" }).policy).toBeNull();
  });
});

describe("the section", () => {
  it("leads with the count under each answer, most restrictive first", () => {
    const text = page({}).replace(/<[^>]+>/g, "");
    expect(text).toContain("13 states ban it throughout pregnancy; 6 ban it from 6 to 12 weeks; 3 ban it from 18 to 22 weeks; 20 ban it from viability or about 24 weeks; 9 set no limit by week.");
    expect(text).toContain("This is not legal advice.");
  });

  it("draws every state once in the groups and once in the table", () => {
    const html = page({});
    expect([...html.matchAll(/<tr data-abbr="(\w+)"/g)].map((m) => m[1]).sort()).toEqual(STATES.map((s) => s.abbr).sort());
    expect([...html.matchAll(/#state-law"/g)]).toHaveLength(STATES.length);
  });

  it("opens a state's law with its words, and no panel for Congress", () => {
    const html = page({ state: "tx" });
    expect(html).toContain('data-state-law="tx"');
    expect(html).toContain("A person may not knowingly perform, induce, or attempt an abortion.");
    expect(html).toContain("/law/tx/");
    expect(page({ state: "us" })).not.toContain("data-state-law");
    expect(page({ state: "ga", policy: "wait" })).toContain("Not read yet");
  });
});
