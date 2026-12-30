// Whether a lobbying source's reports state a position on a bill, said once and read everywhere (K-1110).
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { Lobbied, lobbyRulesView } from "../components/BillConnectionsLobbyRules";
import { lobbyLineNote } from "../lib/connections/lobby-rules-copy";
import { EDGE_KIND_COLOR, EDGE_KIND_DASH, connectionEdgeStyle, connectionEdgeSwatch, type ConnectionTheme } from "../lib/connections/connectionCanvas";
import type { ConnectionsGraph } from "../lib/data/connections";
import { SOURCE_STATES_POSITIONS, noPositionNote, statesPositions } from "../lib/data/lobbyingLabels";
import { lobbiedEdge } from "../lib/data/connectionsLobbyRules";
import type { LobbyOrg } from "../lib/data/lobbyingPublic";
import { billsOf } from "../lib/mcp/tools";

// The page asks who is reading, for its Follow button: here, nobody signed in (K-1225).
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined }), headers: async () => new Headers() }));

// The organization page reads through this one load; the rows here stand in for it.
const loaded = vi.hoisted(() => ({ org: null as unknown }));
vi.mock("@/lib/data/lobbyingLoads", async (orig) => ({ ...(await orig<object>()), loadLobbyOrg: async () => loaded.org }));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  usePathname: () => "/lobbying",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));

const OLD = "Lobbying reports list the bill, not support or oppose positions.";
const LOADERS = "../../../services/ingest/src/kestrel_ingest/lobbying/states/";
const source = (file: string) => readFileSync(new URL(LOADERS + file, import.meta.url), "utf8");

/** The bill panel's lobbying group for one organization's line, as the explorer's read gives it. */
const panel = (edge: Record<string, unknown>) => {
  const node = { key: "org:1", id: "1", kind: "organization", label: "Org", sublabel: "", href: "/lobbying/orgs/1" };
  const view = lobbyRulesView({
    center: { ...node, key: "bill:1", id: "1", kind: "bill" },
    nodes: [node],
    edges: [{ from: "org:1", to: "bill:1", kind: "lobbied", label: "Lobbied", ...edge }],
    asOf: "2026-12-24T00:00:00Z",
  } as unknown as ConnectionsGraph);
  return renderToStaticMarkup(<Lobbied group={view.lobbied} all={{ href: "#lobbying", label: "All" }} />);
};

describe("the table of sources", () => {
  it("has a line for every state in the loaders' registry, and for Washington and Congress", () => {
    const registry = source("live.py").match(/STATES[^=]*= \{([\s\S]*?)\n\}/)![1]!;
    const states = [...registry.matchAll(/"([a-z]{2})":/g)].map((m) => m[1]!);
    expect(states.length).toBeGreaterThan(10);
    expect(Object.keys(SOURCE_STATES_POSITIONS).sort()).toEqual([...states, "wa", "us"].sort());
  });
  it("says true only where the loader stores a position", () => {
    const files: Record<string, string> = { al: "alabama", ca: "california", co: "colorado", ct: "connecticut", ia: "iowa", id: "idaho", il: "illinois", ky: "kentucky", la: "louisiana", md: "maryland", nc: "north_carolina", ne: "nebraska", nv: "nevada", ny: "new_york", oh: "ohio", or: "oregon", sd: "south_dakota", tn: "tennessee", tx: "texas" };
    for (const [place, file] of Object.entries(files)) {
      expect(/["']?position["']?: /.test(source(`${file}.py`).replace(/^\s+position: str.*$/gm, "")), place).toBe(statesPositions(place));
    }
    expect(statesPositions("ocd-jurisdiction/country:us/state:ia/government")).toBe(true);
    expect(statesPositions("ocd-jurisdiction/country:us/state:wa/government")).toBe(false);
    expect(statesPositions("ocd-jurisdiction/country:us/government")).toBe(false);
  });
});

describe("the bill panel", () => {
  /** A line as the explorer's read makes it from one organization's row for a jurisdiction. */
  const line = (state: string, positions: { position: string }[] = []) =>
    lobbiedEdge(
      { j: `ocd-jurisdiction/country:us/state:${state}/government`, filingCount: 1, lastPeriod: "2026-02-01", newest: null as never, positions: positions.map((p) => ({ ...p, words: [], last: "2026-02-01", reports: 1 })) },
      "/lobbying/orgs/1",
    ) as unknown as Record<string, unknown>;

  it.each(["ia", "co"])("never says the reports of %s state no position", (state) => {
    expect(panel(line(state))).not.toContain(OLD);
    expect(panel(line(state))).toContain("No position is stated for the organizations shown.");
    expect(panel(line(state, [{ position: "support" }]))).toContain('<b class="pos-support">Supporting</b>');
  });
  it("keeps the sentence for Washington", () => {
    expect(panel(line("wa"))).toContain(OLD);
  });
  it("keeps the sentence where the source states none", () => {
    expect(panel({})).toContain(OLD);
    expect(panel({})).not.toContain("Position</th>");
  });
  it("colors only one side: undecided, withdrawn and two positions stay plain", () => {
    for (const [statedAll, position] of [["undecided", "other"], ["withdrawn", "other"], ["supporting and opposing", "mixed"]]) {
      const html = panel({ placeStates: true, stated: statedAll, statedAll, position });
      expect(html).toContain(`<b>${statedAll![0]!.toUpperCase()}${statedAll!.slice(1)}</b>`);
      expect(html).not.toMatch(/pos-(support|oppose)/);
    }
  });
});

describe("the explorer's lines", () => {
  const css = readFileSync(new URL("../app/globals.css", import.meta.url), "utf8");
  const dark = css.indexOf("@media (prefers-color-scheme: dark)");
  const token = (block: string, name: string) => new RegExp(`--${name}:\\s*(#[0-9a-f]{6})`, "i").exec(block)![1]!;
  const lum = (hex: string) => {
    const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * c[0]! + 0.7152 * c[1]! + 0.0722 * c[2]!;
  };
  const ratio = (a: string, b: string) => {
    const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
    return (x! + 0.05) / (y! + 0.05);
  };
  const theme = { navy: "navy", amber: "amber", neutral: "neutral", muted: "muted", ink2: "ink2", s2: "s2", s3: "s3" } as ConnectionTheme;
  const color = (kind: "lobbied" | "testified", position?: "pro" | "con" | "mixed" | "other") =>
    connectionEdgeStyle(kind, theme, { from: "a", to: "b", kind, label: "", position }).color;

  it.each(["lobbied", "testified"] as const)("draws a %s line with no single position in the neutral color", (kind) => {
    expect([color(kind), color(kind, "mixed"), color(kind, "other")]).toEqual(["neutral", "neutral", "neutral"]);
    expect([color(kind, "pro"), color(kind, "con")]).toEqual(["navy", "amber"]);
    expect(connectionEdgeSwatch(kind).color).toBe("var(--map-line)");
  });
  it("gives no dark line the dash of a line that can be navy", () => {
    const positioned = [EDGE_KIND_DASH.lobbied, EDGE_KIND_DASH.testified].map(String);
    const dark = Object.entries(EDGE_KIND_COLOR).filter(([, token]) => token === "ink2").map(([kind]) => kind as keyof typeof EDGE_KIND_DASH);
    for (const kind of dark) expect(positioned, kind).not.toContain(String(EDGE_KIND_DASH[kind]));
    expect(EDGE_KIND_COLOR.voted).toBe("neutral");
  });
  it.each([["light", css.slice(0, dark)], ["dark", css.slice(dark)]])("keeps the neutral line clear of the canvas and of navy in the %s theme", (_, block) => {
    expect(ratio(token(block, "map-line"), token(block, "surface"))).toBeGreaterThanOrEqual(3);
    expect(ratio(token(block, "map-line"), token(block, "navy"))).toBeGreaterThanOrEqual(1.9);
  });
});

const MIXED_LINES = "A lobbying line is navy for support alone, amber for opposition alone. Other lines may have multiple positions or neither.";

describe("words for a mixture of places", () => {
  const silent = "A report names a bill; it does not say support or oppose.";
  it("says the silent sentence only where no place listed states positions", () => {
    expect(noPositionNote(["wa", "oh"], "the bills listed here", silent)).toBe(silent);
    expect(noPositionNote(["wa", "ia"], "the bills listed here", silent)).toBe("No position is stated for the bills listed here.");
  });
  it("words the explorer's legend for the lines drawn", () => {
    expect(lobbyLineNote([{ kind: "testified" }])).toBeNull();
    expect(lobbyLineNote([{ kind: "lobbied" }])).toBe("A lobbying report names a bill; it does not say support or oppose.");
    expect(lobbyLineNote([{ kind: "lobbied" }, { kind: "lobbied", placeStates: true }])).toBe("No lobbying line here has a stated position.");
    expect(lobbyLineNote([{ kind: "lobbied" }, { kind: "lobbied", placeStates: true, stated: "Opposing" }])).toBe(MIXED_LINES);
  });
  it("does not say a line with two positions has neither", () => {
    expect(lobbyLineNote([{ kind: "lobbied", placeStates: true, stated: "Opposing" }])).toBe(MIXED_LINES);
  });
});

describe("a filing's bills in MCP and the assistant", () => {
  const bill = { session: "2025", type: "HB", number: 7 };
  it("lists a bill with no stated position as named, never as a position", () => {
    expect(billsOf([bill])).toEqual({ bills_named: [{ bill: "HB 7", session: "2025" }] });
    expect(billsOf([{ ...bill, position: "undecided", as_written: "Undecided" }])).toEqual({ positions: [{ bill: "HB 7", session: "2025", position: "undecided", as_written: "Undecided" }] });
  });
});

describe("the organization page's note", () => {
  const bill = (place: string, position?: string) => ({
    billId: place, identifier: "HB 1", title: "A bill", path: `/bills/${place}/2026/hb-1`, place, first: "2026-02-01", last: "2026-02-01", filingCount: 1, filings: [],
    ...(position ? { positions: [{ position, words: [], last: "2026-02-01", reports: 1 }] } : {}),
  });
  const note = async (bills: ReturnType<typeof bill>[]) => {
    loaded.org = {
      id: "00000000-0000-4000-8000-000000000001", name: "Org", summary: null, sources: [], preparing: [], periods: [], bills, signIns: [], signInBills: [], signInsRead: null,
      names: { wa: "Washington", us: "United States", co: "Colorado", ia: "Iowa", md: "Maryland", nv: "Nevada", or: "Oregon" },
    } as unknown as LobbyOrg;
    const { default: Page } = (await import("../app/(public)/lobbying/orgs/[id]/page")) as unknown as { default: (p: unknown) => Promise<React.ReactElement> };
    const html = renderToStaticMarkup(await Page({ params: Promise.resolve({ id: "00000000-0000-4000-8000-000000000001" }), searchParams: Promise.resolve({}) }));
    return /<p class="note">(A position is shown.*?)<\/p>/.exec(html)![1]!.replace(/<!-- -->/g, "").replace(/&#x27;/g, "'");
  };

  it("names only the places that state no position, never a third one that can", async () => {
    expect(await note([bill("co", "support"), bill("ia"), bill("wa")])).toBe(
      "A position is shown as Colorado's reports state it. Reports filed in Washington name a bill and do not say whether the organization supported or opposed it.",
    );
    expect(await note([bill("co", "support"), bill("ia")])).toBe("A position is shown as Colorado's reports state it.");
  });
  it("names every one of them, however many", async () => {
    expect(await note([bill("ia", "support"), bill("or"), bill("nv"), bill("md"), bill("us"), bill("wa")])).toContain(
      "Reports filed in Washington, Congress, Maryland, Nevada and Oregon name a bill",
    );
  });
});
