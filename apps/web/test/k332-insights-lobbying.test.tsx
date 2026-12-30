// K-332 (decision 0404): the workspace dashboard's filters look chosen, its boxes keep their
// spacing, viewers get no edit hint, the votes panel says "1 bill", and a position menu inside a
// short scrolling table box opens on the side with room inside the box.
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { menuPlacement, placeMenu } from "@/lib/menuPlacement";
import { TrendPanel } from "@/components/InsightTeam";
import { VotesPanel, VOTE_ROWS } from "@/components/InsightVotes";
import type { Insights, PanelMeta, Trend, VoteRow } from "@/lib/data/insights";

const source = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");
const meta: PanelMeta = { sources: [], computedAt: null };
const ctx = { slug: "k332", client: null, j: null };

type Fake = {
  rect: { top: number; bottom: number; left: number; right: number };
  style: Record<string, string>;
  parent: Fake | null;
  tag?: string;
};

function el(f: Fake): HTMLElement {
  const style: Record<string, string> = {};
  const node = {
    tagName: f.tag ?? "DIV",
    style,
    dataset: {} as Record<string, string>,
    scrollHeight: 260,
    offsetWidth: 220,
    getBoundingClientRect: () => f.rect,
    get parentElement() {
      return f.parent ? el(f.parent) : null;
    },
    __computed: f.style,
  };
  return node as unknown as HTMLElement;
}

afterEach(() => vi.unstubAllGlobals());

describe("position menu in a short table box (L-P3)", () => {
  it("opens up inside a 120 px clipping box when the trigger sits near its bottom", () => {
    // Without the box the window has room below, so the old rule opened down and the box cut it off.
    expect(menuPlacement({ top: 470, bottom: 500 }, 900, 260, 320).up).toBe(false);
    expect(menuPlacement({ top: 470, bottom: 500 }, 900, 260, 320, { top: 400, bottom: 520 })).toEqual({
      up: true,
      maxHeight: 62,
    });
  });

  it("placeMenu measures the nearest scrolling ancestor", () => {
    const body: Fake = { rect: { top: 0, bottom: 2000, left: 0, right: 1200 }, style: { overflowX: "hidden", overflowY: "auto" }, parent: null, tag: "BODY" };
    const box: Fake = { rect: { top: 400, bottom: 520, left: 0, right: 800 }, style: { overflowX: "auto", overflowY: "auto" }, parent: body };
    const cell: Fake = { rect: { top: 460, bottom: 510, left: 10, right: 200 }, style: { overflowX: "visible", overflowY: "visible" }, parent: box };
    const sel: Fake = { rect: { top: 470, bottom: 500, left: 20, right: 140 }, style: { overflowX: "visible", overflowY: "visible" }, parent: cell };
    const trigger = el({ ...sel, parent: cell });
    const menu = el({ rect: { top: 504, bottom: 764, left: 20, right: 240 }, style: { position: "absolute" }, parent: sel });
    vi.stubGlobal("window", { innerHeight: 900 });
    vi.stubGlobal("document", { documentElement: { clientWidth: 1200 } });
    vi.stubGlobal("getComputedStyle", (n: { __computed: Record<string, string> }) => n.__computed);
    placeMenu(trigger, menu, 320);
    expect(menu.dataset.up).toBe("");
    expect(menu.style.maxHeight).toBe("62px");
  });

  it("leaves a menu that is not absolutely placed to the window alone", () => {
    const box: Fake = { rect: { top: 400, bottom: 520, left: 0, right: 800 }, style: { overflowX: "auto", overflowY: "auto" }, parent: null };
    const trigger = el({ rect: { top: 470, bottom: 500, left: 20, right: 140 }, style: {}, parent: box });
    const menu = el({ rect: { top: 504, bottom: 764, left: 20, right: 240 }, style: { position: "static" }, parent: box });
    vi.stubGlobal("window", { innerHeight: 900 });
    vi.stubGlobal("document", { documentElement: { clientWidth: 1200 } });
    vi.stubGlobal("getComputedStyle", (n: { __computed: Record<string, string> }) => n.__computed);
    placeMenu(trigger, menu, 320);
    expect(menu.dataset.up).toBeUndefined();
    expect(menu.style.maxHeight).toBe("320px");
  });
});

describe("dashboard filters look chosen (L-P9a, L-N3d)", () => {
  it("the trend's position side is a Segmented control with the chosen side marked", () => {
    const trend = { days: [], billCount: 0, computedAt: null } as unknown as Trend;
    const html = renderToStaticMarkup(
      <TrendPanel trend={trend} meta={meta} ctx={ctx} side="support" sideHref={(s) => `/w/k332/insights?lean=${s}`} />,
    );
    expect(html).toMatch(/<div class="view-switch"[^>]*><nav class="seg" aria-label="Position">/);
    expect(html).toMatch(/<a[^>]*aria-current="page"[^>]*>Support<\/a>/);
    expect(html).not.toMatch(/aria-current="page"[^>]*>All positions/);
  });

  it("the client filter is a Segmented control inside a view switch", () => {
    // The filter moved out of the page into its own component (K-1075).
    const page = source("app/w/[ws]/insights/page.tsx");
    const filters = source("components/DashboardFilters.tsx");
    expect(page).toContain("<DashboardFilters");
    expect(filters).toMatch(/<div className="view-switch"[^>]*>\s*<Segmented\s+label="Client"/);
    expect(filters).toMatch(/current=\{client \?\? ""\}/);
    for (const text of [page, filters]) expect(text).not.toMatch(/<nav className="row" aria-label="Client">/);
  });
});

describe("viewers get no edit hint (U-S10a)", () => {
  it("offers 'Add bills to a list' only to a member who can edit", () => {
    const page = source("app/w/[ws]/insights/page.tsx");
    expect(page).toMatch(/ws\.canEdit \? \(\s*<>\s*\{" "\}\s*<Link href=\{base\}>Add bills to a list<\/Link>/);
  });
});

describe("votes and captions (T-N8d, L-N3c)", () => {
  function vote(i: number): VoteRow {
    return {
      vote_id: `00000000-0000-4000-8000-${String(i).padStart(12, "0")}`, bill_id: "b1", identifier: "HB 1",
      title: "A bill", position: "support", abbr: "wa", chamber: "House", committee: null,
      voted_on: "2027-02-19", motion: "Final passage", motion_kind: "passage", direction: null, result: "pass",
      ayes: 50, nays: 47, margin: 3, close: false, our_way: true, split_count: 0, splits: [],
    } as VoteRow; // prettier-ignore
  }

  it("says '1 bill in all', not '1 bills'", () => {
    const view = {
      votes: Array.from({ length: VOTE_ROWS + 1 }, (_, i) => vote(i)),
      legislatures: [{ abbr: "wa", name: "Washington" }],
      meta: { votes: meta },
    } as unknown as Insights;
    const html = renderToStaticMarkup(<VotesPanel view={view} ctx={ctx} />);
    expect(html).toContain("bill in all.");
    expect(html).not.toContain("bills in all");
    // The two boxes are stacked, so they do not touch.
    expect(html).toMatch(/<div class="stack"><div class="box scroll-x"><table class="t" data-vote-groups/);
    expect(html).toContain('class="clamp-3" title="A bill"');
  });

  it("uses no <caption> as a visible heading in the attention panels", () => {
    const attention = source("components/InsightAttention.tsx");
    for (const m of attention.matchAll(/<caption([^>]*)>/g)) expect(m[1]).toContain("sr-only");
    expect(attention).toMatch(/<h3 id="cutoffs-missed">/);
    expect(attention).toMatch(/aria-labelledby="cutoffs-missed"/);
    expect(attention).toMatch(/aria-labelledby=\{`week-/);
    expect(attention).toMatch(/<Pager\b/);
  });

  it("uses the em dash for an empty sponsor cell", () => {
    expect(source("components/InsightVotes.tsx")).not.toMatch(/<span className="note">-<\/span>/);
  });
});

describe("lobbying page (L-P10b, T-P11b)", () => {
  const page = source("app/w/[ws]/lobbying/page.tsx");
  it("sections use the section spacing, row buttons are small, source lines use .source", () => {
    expect(page).not.toMatch(/<section className="mt-[45]/);
    expect(page.match(/<section className="section/g)?.length).toBe(4);
    expect(page).toMatch(/className="btn small"\s+href=\{logHref/);
    // K-452: Remove takes ConfirmButton's own small danger style, as every remove does.
    expect(page).toMatch(/thing=\{`the entry of \$\{formatDate\(e\.activityOn\)\}`\}\s+label=\{`Remove the entry/);
    expect(page).not.toMatch(/<p className="note mt-2">/);
  });
});
