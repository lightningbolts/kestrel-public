// K-1071: the assistant draws charts in the chat, only from rows a tool returned this turn, and a
// saved chat opens with the same charts (decision 0935).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { chartMarkdown, chartOf, stateOf, type ChatChart } from "@/lib/assistant/chart";
import { buildChart } from "@/lib/assistant/chartBuild";
import { HandleStore } from "@/lib/assistant/handles";
import { topicLaw } from "@/lib/assistant/topicLaw";
import { toolDefsFor, type AssistantToolDeps } from "@/lib/assistant/tools";
import { runTurn, type TurnEvent } from "@/lib/assistant/turn";
import type { ToolAdapter, ToolStreamArgs } from "@/lib/ai/providers/tools";
import { messageBody } from "@/lib/assistant/client/history";
import { chatMarkdown } from "@/lib/assistant/client/export";
import { ChatChartView } from "@/components/assistant/ChatChart";
import { POLICY_TOPICS } from "@/lib/topics/policies";

const ORIGIN = "https://kestrel.test";
const NOW = Date.UTC(2026, 11, 25);
const BILLS = [
  { state: "Washington", n: "120", url: `${ORIGIN}/bills?j=wa` },
  { state: "Oregon", n: 45, url: "https://elsewhere.test/x" },
  { state: "Idaho", n: 0, url: null },
];

function draw(args: Record<string, unknown>, rows: Record<string, unknown>[] = BILLS, meta: unknown = null) {
  const store = new HandleStore();
  store.keep("query", rows, meta);
  return buildChart("c1", { kind: "bar", title: "Housing bills by state", unit: "bills", handle: "r1", label: "state", value: "n", ...args }, {
    store, source: [JSON.stringify({ rows })], urls: new Set([`${ORIGIN}/bills?j=wa`]), origin: ORIGIN, now: NOW,
  });
}
function chart(args: Record<string, unknown>, rows?: Record<string, unknown>[], meta?: unknown): ChatChart {
  const built = draw(args, rows, meta);
  if (!built.ok) throw new Error(built.message);
  return built.chart;
}
const refusal = (args: Record<string, unknown>, rows?: Record<string, unknown>[]) => {
  const built = draw(args, rows);
  return built.ok ? null : built.message;
};
const copied = (rows: unknown, args = {}) => refusal({ handle: undefined, rows, ...args });

describe("what a chart may hold", () => {
  it("draws a handle's rows, and links only to pages a tool returned", () => {
    expect(chart({ link: "url" }).rows).toEqual([
      { label: "Washington", value: 120, href: "/bills?j=wa" }, { label: "Oregon", value: 45 }, { label: "Idaho", value: 0 },
    ]);
    expect(chart({}).asOf).toBe("2026-12-25");
  });
  it("refuses a figure no tool returned", () => {
    expect(copied([{ label: "Washington", value: "121" }])).toContain("No tool result in this turn holds 121");
    expect(copied([{ label: "Washington", value: "banned" }])).toContain("holds banned");
    expect(copied([{ label: "Washington", value: "120" }, { label: "Oregon", value: 45 }])).toBeNull();
  });
  it("names what is wrong with a handle, a column, or a repeated label", () => {
    expect(refusal({ handle: "r9" })).toContain("no result handle r9");
    expect(refusal({ value: "count" })).toContain("Its columns are state, n, url");
    expect(refusal({}, [{ state: "Ohio", n: 30 }, { state: "Ohio", n: 31 }])).toContain("Group the rows by state first");
  });
  it("shows a table for fewer than 20 bills", () => {
    const few = [{ state: "Ohio", n: 3 }, { state: "Iowa", n: 4 }];
    expect(chart({}, few).kind).toBe("table");
    expect(chart({ kind: "map" }, few).kind).toBe("table");
    expect(chart({ unit: "dollars" }, few).kind).toBe("bar");
  });
  it("says when the result was cut short", () => {
    expect(chart({}, BILLS, { capped: true }).partial).toBe(true);
    expect(chart({}).partial).toBeUndefined();
  });
  it("puts dates in order and keeps a line to four series", () => {
    const months = ["2026-03", "2026-01", "2026-02"].map((state, i) => ({ state, n: 30 + i, party: "D" }));
    expect(chart({ kind: "line", series: "party" }, months).rows.map((r) => r.label)).toEqual(["2026-01", "2026-02", "2026-03"]);
    const five = [0, 1, 2, 3, 4].flatMap((p) => months.map((m) => ({ ...m, party: `p${p}` })));
    expect(refusal({ kind: "line", series: "party" }, five)).toContain("at most 4 series");
  });
  it("maps states only, and needs an order for answers", () => {
    expect(refusal({ kind: "map" }, [{ state: "Cook County", n: 40 }])).toContain("is not a state");
    const answers = [{ state: "Ohio", n: "Allowed" }, { state: "tx", n: "Banned" }, { state: "Iowa", n: "Not read" }];
    expect(refusal({ kind: "map", unit: "" }, answers)).toContain("needs `order`");
    expect(chart({ kind: "map", unit: "", order: ["Allowed", "Banned"] }, answers).order).toEqual(["Allowed", "Banned"]);
    expect([stateOf("tx"), stateOf("Texas"), stateOf("US"), stateOf("constructor")]).toEqual(["tx", "tx", null, null]);
  });
});

describe("state law for the assistant", () => {
  it("draws every policy as a map without inventing an answer for an unread state", () => {
    for (const topic of POLICY_TOPICS) for (const policy of topic.policies) {
      const value = topicLaw({ topic: topic.concept, policy: policy.key }, ORIGIN) as { rows: Record<string, unknown>[]; answers_least_to_most: string[]; read_on: string; read_by: string };
      expect(value.rows).toHaveLength(51);
      const store = new HandleStore();
      store.keep("get_topic_law", value.rows, { read_on: value.read_on, read_by: value.read_by });
      const urls = new Set(value.rows.flatMap((r) => (typeof r.url === "string" ? [r.url] : [])));
      const built = buildChart("m", { kind: "map", title: policy.question, handle: "r1", label: "state", value: "answer", link: "url", order: value.answers_least_to_most }, { store, source: [], urls, origin: ORIGIN, now: NOW });
      if (!built.ok) throw new Error(built.message);
      expect(built.chart.asOf).toBe(topic.readOn);
      expect(renderToStaticMarkup(<ChatChartView chart={built.chart} />)).toContain("not legal advice");
    }
  });
  it("says which topics it holds, and is offered with the chart on the reader's key only", () => {
    expect(topicLaw({ topic: "housing" }, ORIGIN)).toContain("Nobody has compared state law on housing yet");
    const names = (device: boolean) => toolDefsFor("public", device).map((t) => t.name);
    expect(names(false)).toEqual(expect.arrayContaining(["show_chart", "get_topic_law"]));
    expect(names(true)).not.toContain("show_chart");
  });
});

describe("a chart on the wire, in a saved chat, and on the page", () => {
  const sample = (): ChatChart => chart({ link: "url" });
  it("survives a save, and drops a shape or an address it does not know", () => {
    const body = messageBody("assistant", { provider: "anthropic", model: "m", mode: "byok" } as never, "a", [], [], { charts: [sample()] } as never);
    const back = JSON.parse(JSON.stringify(body)) as { checks: { charts: unknown[] } };
    expect(chartOf(back.checks.charts[0])).toEqual(sample());
    expect(chartOf({ ...sample(), kind: "script" })).toBeNull();
    expect(chartOf({ ...sample(), rows: [{ label: "x", value: "9" }] })).toBeNull();
    for (const href of ["javascript:alert(1)", "//evil.test", "/\\evil.test", "https://evil.test"]) {
      expect(chartOf({ ...sample(), rows: [{ label: "x", value: 1, href }] })!.rows[0]).toEqual({ label: "x", value: 1 });
    }
  });
  it("writes its figures, its date, and its links", () => {
    const html = renderToStaticMarkup(<ChatChartView chart={sample()} />);
    expect(html).toContain("Source: Kestrel records read Dec 25, 2026.");
    expect(html).toContain('href="/bills?j=wa"');
    expect(html.match(/chat-bars-value/g)).toHaveLength(3);
  });
  it("breaks a line at a missing figure instead of drawing over it", () => {
    const rows = [["2021", "D", 30], ["2022", "D", 31], ["2023", "D", 32], ["2021", "R", 10], ["2023", "R", 12]].map(([state, party, n]) => ({ state, party, n }));
    const html = renderToStaticMarkup(<ChatChartView chart={chart({ kind: "line", series: "party" }, rows)} />);
    const paths = [...html.matchAll(/class="chat-line-path" d="(M0[^"]+)"/g)].map((m) => m[1]!);
    expect(paths.map((d) => d.match(/M/g)!.length)).toEqual([1, 2]);
    expect(html).toContain('stroke="var(--dem)"');
  });
  it("downloads as a Markdown table", () => {
    expect(chartMarkdown(sample())).toContain("| Washington | 120 |");
    expect(chatMarkdown("T", [{ question: "q", answer: "a", charts: [sample()] }], new Date(NOW))).toContain("**Housing bills by state**");
  });
});

describe("a turn that draws a chart", () => {
  it("sends the chart, tells the model it is drawn, and refuses one the results do not support", async () => {
    const steps: ToolStreamArgs[] = [];
    const args = (value: string) => ({ kind: "bar", title: "Housing bills by state", unit: "bills", rows: [{ label: "Washington", value }, { label: "Oregon", value: "45" }] });
    const outcomes = [
      { toolCalls: [{ id: "q", name: "query", args: {} }] },
      { toolCalls: [{ id: "bad", name: "show_chart", args: args("999") }, { id: "good", name: "show_chart", args: args("120") }] },
      { text: "Washington has the most." },
    ];
    const adapter = ((input: ToolStreamArgs) => {
      const outcome = outcomes[steps.length]!;
      steps.push({ ...input, messages: [...input.messages] });
      return (async function* () {
        return { outcome, text: "text" in outcome ? outcome.text : "", model: "m", inputTokens: 1, outputTokens: 1, finishReason: "stop" };
      })();
    }) as unknown as ToolAdapter;
    const deps = { userId: "u", tier: "public", guest: false, origin: ORIGIN, proposals: false } as unknown as AssistantToolDeps;
    const turn = runTurn({ provider: "anthropic", model: "m", messages: [{ role: "user", text: "Compare them" }] }, {
      tools: deps, provider: "anthropic", model: "m", key: "k", generationId: "g", startedAt: NOW, now: () => NOW, adapter,
      runTool: async () => ({ ok: true, value: { rows: [{ state: "Washington", n: 120 }, { state: "Oregon", n: 45 }] } }),
    });
    const events: TurnEvent[] = [];
    for await (const event of turn) events.push(event);
    expect(events.flatMap((e) => (e.type === "chart" ? [e.chart.id] : []))).toEqual(["good"]);
    expect(events.flatMap((e) => (e.type === "tool" ? [[e.name, e.ok]] : []))).toEqual([["query", true], ["show_chart", false], ["show_chart", true]]);
    const told = steps[2]!.messages.filter((m) => m.role === "tool" && m.name === "show_chart").map((m) => ("content" in m ? m.content : ""));
    expect(told[0]).toContain("No tool result in this turn holds 999");
    expect(told[1]).toContain("Drawn as a bar above your answer");
  });
});
