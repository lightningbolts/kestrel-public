// K-404 (decision 0462): the tile map and the source lines. Checked: a source line
// with one source is one sentence and with several a list, newest first, the rest folded under
// "Show all N sources"; loaded tiles carry a shade from their figure and the number in their name,
// under a legend that names the figure, and an unloaded state stays an outline; the map's
// caption spans its sources' read times, never one legislature's source alone.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { OtherLegislatures, tileMeasure, tileShades } from "@/components/OtherLegislatures";
import { SourceLine } from "@/components/SourceLine";
import type { Legislature } from "@/lib/data/dashboards";
import { readSpanPhrase } from "@/lib/sources";

const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'").replace(/&amp;/g, "&");
const items = (html: string) => [...html.matchAll(/<li[^>]*>([\s\S]*?)<\/li>/g)].map((m) => text(m[1]!));
const css = (file: string) =>
  readFileSync(join(__dirname, "..", "app", ...file.split("/")), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

const TZ = "America/Los_Angeles";
// Five sources, out of order, one of them twice: the older read of Open States must not win.
const FIVE = [
  { adapter: "oh-solar", asOf: "2026-12-03T07:46:00Z" },
  { adapter: "openstates", asOf: "2026-12-01T22:52:00Z" },
  { adapter: "mi-legislature", asOf: "2026-12-03T08:02:00Z" },
  { adapter: "openstates", asOf: "2026-11-30T10:00:00Z" },
  { adapter: "tx-tlo", asOf: "2026-12-02T12:00:00Z" },
  { adapter: "va-lis", asOf: "2026-12-02T09:00:00Z" },
];

describe("a source line", () => {
  it("with one source is one sentence, as before", () => {
    const html = renderToStaticMarkup(<SourceLine sources={[{ adapter: "openstates", asOf: "2026-12-01T22:52:00Z" }]} timeZone={TZ} />);
    expect(html).toBe('<p class="source">As of Dec 1, 2026, 2:52 PM PST, from Open States.</p>');
  });

  it("with several renders one summary line and a disclosure listing every source newest first", () => {
    const html = renderToStaticMarkup(<SourceLine sources={FIVE} timeZone={TZ} />);
    expect(html).not.toContain("; ");
    expect(html).toMatch(/^<div class="source source-list"><details class="source-disclosure"><summary class="source-toggle-row"><span class="source-summary">As of .+ to .+, from 5 sources\.<\/span>/);
    expect(html).toContain("View all 5 sources");
    expect(html).toContain("Hide sources");
    expect(items(html)).toEqual([
      "The Michigan Legislature's bill feed and web services, as of Dec 3, 2026, 12:02 AM PST",
      "The Ohio Legislature's website, as of Dec 2, 2026, 11:46 PM PST",
      "Texas Legislature Online, as of Dec 2, 2026, 4:00 AM PST",
      "Virginia's Legislative Information System, as of Dec 2, 2026, 1:00 AM PST",
      "Open States, as of Dec 1, 2026, 2:52 PM PST",
    ]);
  });

  it("keeps a source name's own case, capitalizing only a leading 'the'", () => {
    const html = renderToStaticMarkup(
      <SourceLine sources={[{ adapter: "govinfo-billstatus", asOf: "2026-12-01T22:52:00Z" }, { adapter: "oh-solar", asOf: "2026-12-01T20:00:00Z" }]} timeZone={TZ} />,
    );
    expect(items(html)).toEqual(["govinfo, as of Dec 1, 2026, 2:52 PM PST", "The Ohio Legislature's website, as of Dec 1, 2026, 12:00 PM PST"]);
  });

  it("folds multiple sources cleanly with true total count", () => {
    const html = renderToStaticMarkup(<SourceLine sources={FIVE.slice(0, 5)} timeZone={TZ} />);
    expect(items(html)).toHaveLength(4);
    expect(html).toContain("View all 4 sources");
  });

  it("styles the list with no bullets and a compact pill disclosure, in the source rules", () => {
    const g = css("globals.css");
    expect(g).toMatch(/\.source-drawer \{[^}]*list-style: none/);
    expect(g).toMatch(/\.source-toggle \{[^}]*border-radius: 999px/);
  });
});

const legislature = (abbr: string, figures: Partial<Record<"introduced" | "acted_7d", number>>, adapter = `${abbr}-feed`): Legislature => ({
  abbr,
  reasons: {},
  name: `State ${abbr.toUpperCase()}`,
  title: "Legislature",
  kind: "state",
  sessionName: "2025-2026",
  computedAt: new Date("2026-12-02T15:00:00Z"),
  sources: [{ adapter, asOf: `2026-12-0${(abbr.charCodeAt(0) % 3) + 1}T1${abbr.charCodeAt(1) % 10}:00:00Z` }] as never,
  timeZone: "America/New_York",
  notCurrent: [],
  figures: Object.fromEntries(Object.entries(figures).map(([m, v]) => [m, { id: `${abbr}-${m}`, value: v, bills: v }])) as never,
  chambers: [],
  makeup: null,
  representation: {},
  senators: [],
});

describe("the tile map", () => {
  const states = [
    legislature("oh", { introduced: 900, acted_7d: 120 }),
    legislature("mi", { introduced: 700, acted_7d: 40 }),
    legislature("tx", { introduced: 5000, acted_7d: 4 }),
    legislature("va", { introduced: 300, acted_7d: 0 }),
    legislature("wa", { introduced: 1200 }),
    legislature("ca", {}),
  ];

  it("shades loaded tiles by bills with an action in the last seven days, with the number in each name", () => {
    expect(tileMeasure(states).measure).toBe("acted_7d");
    const html = renderToStaticMarkup(<OtherLegislatures states={states} congress={null} />);
    const tile = (abbr: string) => new RegExp(`<li[^>]*data-abbr="${abbr}"[^>]*><a ([^>]*)>`).exec(html)?.[1] ?? "";
    expect(tile("oh")).toMatch(/class="tile-s4"/);
    expect(tile("oh")).toContain('aria-label="State OH: 120 bills with an action in the last seven days"');
    expect(tile("oh")).toContain('title="State OH: 120 bills with an action in the last seven days"');
    // An idle state (0 this week) stays unshaded, counted in the idle note (K-431, decision 0489).
    expect(tile("va")).not.toContain("class=");
    expect(tile("va")).toContain("State VA: 0 bills with an action");
    // Loaded with no figure for the measure: the neutral fill and the name alone.
    expect(tile("wa")).not.toContain("class=");
    expect(tile("wa")).toContain('aria-label="State WA"');
    // Not loaded: an outline, unlinked, out of the accessibility tree.
    expect(html).not.toContain('data-abbr="ca"');
    expect(html).toMatch(/<li style="grid-column:2;grid-row:5" class="tile-off" aria-hidden="true"><\/li>/);
  });

  it("names the scale in a legend, with each step's range", () => {
    const html = renderToStaticMarkup(<OtherLegislatures states={states} congress={null} />);
    const legend = /<div class="tile-legend">([\s\S]*?)<\/div>/.exec(html)![1]!;
    expect(legend).toContain("<p>Bills with an action in the last seven days.</p>");
    const { bins } = tileShades(states, "acted_7d");
    expect(items(legend)).toHaveLength(bins.length);
    expect(legend).toContain('class="swatch tile-s4"');
    expect(items(legend).at(-1)).toMatch(/ to 120$/);
  });

  it("falls back to bills introduced, and says so, when no state has the week's figure", () => {
    const older = [legislature("oh", { introduced: 900 }), legislature("mi", { introduced: 100 })];
    expect(tileMeasure(older).measure).toBe("introduced");
    const html = renderToStaticMarkup(<OtherLegislatures states={older} congress={null} />);
    expect(html).toContain("<p>Bills introduced this session.</p>");
    expect(html).toContain('aria-label="State OH: 900 bills introduced this session"');
  });

  it("shades only in navy steps over the neutral fill, never a party color", () => {
    const home = css("styles/home.css");
    const pcts = [1, 2, 3, 4].map((n) => {
      const m = new RegExp(`\\.tilegrid a\\.tile-s${n}[^{]*\\{ background: color-mix\\(in srgb, var\\(--navy\\) (\\d+)%, var\\(--sunk\\)\\)`).exec(home);
      return Number(m?.[1]);
    });
    // Each step darker than the last.
    expect(pcts).toEqual([...pcts].sort((a, b) => a - b));
    expect(new Set(pcts).size).toBe(4);
    const tiles = home.split("\n").filter((l) => /tile-|tilegrid/.test(l)).join("\n");
    expect(tiles).not.toMatch(/--(dem|rep|ind)\b|#[0-9a-f]{3,8}\b|gradient/i);
  });

  it("captions the map with the span of its sources' read times, never one legislature's source", () => {
    const html = renderToStaticMarkup(<OtherLegislatures states={states} congress={null} />);
    const caption = /<figcaption>([\s\S]*?)<\/figcaption>/.exec(html)![1]!;
    const first = text(/<p class="source">([\s\S]*?)<\/p>/.exec(caption)![1]!);
    expect(first).toMatch(/^As of .+ to .+, from 5 sources\.$/);
    expect(first).not.toMatch(/from the |from State /);
    // The five loaded states (not California), every source folded, the newest first.
    expect(caption).toContain("View all 5 sources");
    expect(items(caption)).toHaveLength(5);
  });

  it("gives the span oldest to newest, and one time when every source read at once", () => {
    expect(readSpanPhrase(FIVE, TZ)).toBe("As of Dec 1, 2026, 2:52 PM PST to Dec 3, 2026, 12:02 AM PST, from 5 sources");
    const same = [
      { adapter: "a", asOf: "2026-12-01T22:52:00Z" },
      { adapter: "b", asOf: "2026-12-01T22:52:00Z" },
    ];
    expect(readSpanPhrase(same, TZ)).toBe("As of Dec 1, 2026, 2:52 PM PST, from 2 sources");
    expect(readSpanPhrase([{ adapter: "a", asOf: null }], TZ)).toBeNull();
  });
});
