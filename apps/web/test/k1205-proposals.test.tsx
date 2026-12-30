// K-1205 (decision 0976): what legislatures are proposing on one question, beside each state's law.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }), usePathname: () => "/dashboards/topics", useSearchParams: () => new URLSearchParams() }));

import { TopicPolicies } from "@/components/topics/TopicPolicies";
import { parseTopicAddress } from "@/lib/topics/address";
import { PolicyProposals } from "@/components/topics/PolicyProposals";
import { interpretTopic } from "@/lib/topics/interpret";
import { policyTopic, type Policy } from "@/lib/topics/policies";
import type { Proposals, ReadResult } from "@/lib/topics/reads";
import type { Group } from "@/lib/data/topicCompare";

const policy: Policy = { ...policyTopic(interpretTopic("abortion").parts)!.policies[0]!, bills: "clinic distance or clinic buffer" };
const cell = (abbr: string, window: string, group: Group, bills: number) => ({ abbr, window, chamber: "lower" as const, group, bills, latest: null });
const loaded = ["tx", "wa", "us"].map((abbr) => ({ abbr, name: abbr, kind: "state", timeZone: "UTC" }));
const value: Proposals = {
  cube: { loaded, windows: [], cells: [cell("tx", "2023-2024", "ended", 2), cell("tx", "2025-2026", "enacted", 1), cell("tx", "2025-2026", "ended", 6), cell("wa", "2025-2026", "open", 1), cell("us", "2025-2026", "open", 3)] },
  held: ["tx", "wa"].flatMap((abbr) => ["2023-2024", "2025-2026"].map((window) => ({ abbr, window }))),
  newest: [{ id: "b-tx", abbr: "tx", identifier: "HB 12", title: "Relating to clinic distance.", path: "/bills/tx/89R/hb-12" }],
};
const page = async (res: ReadResult<Proposals>, p: Policy = policy, more: object = {}) =>
  renderToStaticMarkup(await PolicyProposals({ policy: p, q: "clinic distance or clinic buffer", promise: Promise.resolve(res), ...more }));

describe("what legislatures are proposing", () => {
  it("says how many bills, what became of them, and links to them", async () => {
    const html = await page({ kind: "ok", value });
    expect(html).toContain("<strong>13 bills</strong> in 3 legislatures match this question: 1 became law, 4 are open and 8 ended without becoming law.");
    expect(html).toContain("/bills?q=clinic+distance+or+clinic+buffer");
    expect(html).toContain('href="/bills/tx/89R/hb-12"');
    expect(await page({ kind: "ok", value }, policy, { billBase: "/w/acme/bills" })).toContain('href="/w/acme/bills/b-tx"');
  });
  it("shows the trend over the legislatures held for both periods, with the law beside the bills", async () => {
    const html = await page({ kind: "ok", value });
    // Congress is held for neither, so its three bills are not read as a rise.
    expect(html).toMatch(/Bills rose from 2 in 2023-2024 to 8 in 2025-2026( so far)?\. Only the 2 legislatures whose bills Kestrel holds for both periods are counted: 1 of them had such a bill, then 2\./);
    const tx = /<tr data-abbr="tx".*?<\/tr>/.exec(html)![0];
    expect(tx).toContain(`</i>${policy.readings.find((r) => r.abbr === "tx")!.value}`);
    expect(/<tr data-abbr="us".*?<\/tr>/.exec(html)![0]).toContain("Not compared");
  });
  it("never calls a bill law, nor a missing match no bill", async () => {
    expect(await page({ kind: "ok", value })).toContain("A bill is not law until it is enacted.");
    expect(await page({ kind: "ok", value: { ...value, cube: { loaded, windows: [], cells: [] } } })).toContain("A bill worded another way may exist.");
    expect(await page({ kind: "timeout" })).toContain("took too long");
    expect(await page({ kind: "ok", value }, { ...policy, bills: undefined })).toContain("match the whole topic");
  });
});

describe("telling the two kinds of question, and law from bills, apart", () => {
  const base = policyTopic(interpretTopic("abortion").parts)!;
  const topic = { ...base, policies: [{ ...base.policies[0]!, standing: "settled" as const }, { ...base.policies[1]!, standing: "emerging" as const }] };
  const draw = (sp: object = {}) => renderToStaticMarkup(<TopicPolicies topic={topic} addr={parseTopicAddress({ q: "abortion", ...sp })} proposals={<div className="topic-proposals" />} />);
  it("marks an emerging question in the tabs and says what that means where it is shown", () => {
    expect(draw().match(/seg-note">Emerging</g)).toHaveLength(1);
    expect(draw()).toContain("Settled question");
    expect(draw({ policy: topic.policies[1]!.key })).toContain("many legislatures have bills on it. Expect blanks below.");
    // A question nobody weighed is given neither name.
    expect(renderToStaticMarkup(<TopicPolicies topic={base} addr={parseTopicAddress({ q: "abortion" })} />)).not.toMatch(/Settled question|Emerging/);
  });
  it("puts the law under its own heading, and the bills under one that says they are not law", async () => {
    expect(draw().indexOf("What the law says today")).toBeLessThan(draw().indexOf("topic-proposals"));
    expect(await page({ kind: "ok", value })).toContain("Bills, not current law");
  });
});
