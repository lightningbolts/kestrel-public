// K-1051 (decision 0919), in headless Chrome with the site's own stylesheets:
// - every <summary> in app and components draws the site's arrow, never the browser's triangle;
// - no field cuts its hint (placeholder) short at 320, 375, 768 or 1440 px;
// - the lobbying entry's fields fill their columns, with even gaps between them.
import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { renderToString } from "react-dom/server";
import type { ReactNode } from "react";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { cleanUp, openHtml } from "./k1051-page";
import { SCENES } from "./k1051-scenes";
import { FORMS } from "./k1051-forms";

vi.mock("@/lib/actions/workspace", () => ({ createListAction: async () => undefined, createWorkspaceAction: async () => undefined }));
vi.mock("@/lib/actions/savedViews", () => ({ changeViewAction: async () => undefined }));
vi.setConfig({ testTimeout: 60_000 });

const WEB = join(__dirname, "..");
/** The stylesheets a page or a component imports for itself, after the site's. */
const OWN_CSS = ["app/(public)/landing.css", "app/account/ai/ai.css", "components/map/map.css", "components/topics/topics.css"].map((f) => readFileSync(join(WEB, f), "utf8")).join("\n");
let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 60_000);
afterAll(() => {
  browser?.close();
  cleanUp();
});

type Fold = { at: string; details: string; summary: string };
/** Every <summary> in app and components, with its own classes and its <details>'s. */
function folds(): Fold[] {
  const cls = (tag: string) => tag.match(/className="([^"]*)"/)?.[1] ?? "";
  return ["app", "components"].flatMap((dir) =>
    (readdirSync(join(WEB, dir), { recursive: true }) as string[])
      .filter((f) => f.endsWith(".tsx"))
      .sort()
      .flatMap((f) => {
        const src = readFileSync(join(WEB, dir, f), "utf8").replace(/^\s*(\/\/|\*|\/\*).*$/gm, "");
        return [...src.matchAll(/<summary(?=[\s>])/g)].map((m) => {
          const from = src.lastIndexOf("<details", m.index);
          return { at: `${relative(WEB, join(WEB, dir, f))}#${src.slice(0, m.index).split("<summary").length}`, details: cls(src.slice(from, m.index)), summary: cls(src.slice(m.index, src.indexOf(">", m.index)) + ">") };
        });
      }),
  );
}
/** Lists whose heads have never had a mark of any kind: docs/decisions/0919 names them. */
const BARE = /(^| )(fn-pkg|fn-agency|what-amends)( |$)/;
/** Folds with an arrow of their own that never stand in the bill page's aside, which draws one too. */
const NOT_ASIDE = /cited-es|kmap-seats-table|conn-filter-links/;
/** Where a fold can stand and be drawn otherwise. */
const PLACES = ["", "ws-area", "ws-bill|aside", "alert-rows", "topic-saved", "ac-preview", "ask-preview", "ask-ai-subject-facts", "section", "aside|box", "t hearings"];

describe("the site's arrow on every fold", () => {
  it.each([1440, 375])("at %i px no fold shows the browser's triangle, and each shows one arrow", async (width) => {
    const all = folds();
    expect(all.length).toBeGreaterThan(50);
    const html = PLACES.flatMap((place) => {
      const wrap = place.split("|").filter(Boolean);
      return all.filter((f) => !(place === "ws-bill|aside" && (NOT_ASIDE.test(f.details) || f.at.startsWith("app/(public)/law/")))).map((f) => `${wrap.map((c) => `<div class="${c}">`).join("")}<details class="${f.details}" data-at="${f.at} in ${place || "a page"}" data-bare="${BARE.test(f.details) || f.summary.includes("law-outline-row")}"><summary class="${f.summary}">Words</summary><p>More</p></details>${wrap.map(() => "</div>").join("")}`);
    }).join("");
    await openHtml(browser, "", html, "folds", { width, css: OWN_CSS });
    const wrong = await browser.evaluate<string[]>(`[...document.querySelectorAll("#root details")].flatMap((d) => {
      const s = d.querySelector("summary"); const css = getComputedStyle(s);
      if (s.getClientRects().length === 0) return [];
      const stock = css.display.includes("list-item") && css.listStyleType !== "none";
      const drawn = ["::before", "::after"].filter((p) => { const c = getComputedStyle(s, p); return c.content !== "none" && c.display !== "none" && (c.backgroundImage !== "none" || c.borderRightStyle !== "none"); }).length;
      const quiet = s.matches(".btn, .avatar-trigger, .foot-group-head, .kmap-legend-summary, .law-nav-trigger, .source-toggle-row") || d.matches(".menu, .law-nav") || d.dataset.bare === "true";
      return stock ? [d.dataset.at + ": the browser's triangle"] : drawn > 1 || (drawn === 0 && !quiet) ? [d.dataset.at + ": " + drawn + " arrows"] : [];
    })`);
    expect(wrong).toEqual([]);
  });
  it("points right when closed and down when open", async () => {
    await openHtml(browser, "", `<details class="saved-view-edit"><summary>Edit</summary><p>x</p></details><details open class="saved-view-edit"><summary>Edit</summary><p>x</p></details>`, "arrow", { width: 1440 });
    const turns = await browser.evaluate<string[]>(`[...document.querySelectorAll("#root summary")].map((s) => getComputedStyle(s, "::before").transform)`);
    expect(turns[0]).toMatch(/^matrix\(0, -1, 1, 0/);
    expect(turns[1]).toMatch(/^matrix\(1, 0, 0, 1/);
  });
});

const router = { push: () => undefined, replace: () => undefined, refresh: () => undefined, prefetch: () => undefined, back: () => undefined, forward: () => undefined };
const show = (part: () => ReactNode) => renderToString(<AppRouterContext.Provider value={router as never}>{part()}</AppRouterContext.Provider>);
const PARTS: Record<string, () => ReactNode> = { ...Object.fromEntries(["entry", "invite", "bulk", "views", "position"].map((k) => [k, SCENES[k]!])), ...FORMS };
const WIDTHS = [320, 375, 768, 1440];

describe("hints", () => {
  it.each(Object.keys(PARTS))("%s: no hint is cut short at any width", async (name) => {
    const cut: string[] = [];
    let seen = 0;
    for (const width of WIDTHS) {
      await openHtml(browser, "", show(PARTS[name]!), name, { width, css: OWN_CSS });
      const r = await browser.evaluate<{ seen: number; cut: string[] }>(`(() => { document.querySelectorAll("#root details").forEach((d) => { d.open = true; });
        const all = [...document.querySelectorAll("#root :is(input, textarea)[placeholder]")].filter((e) => e.getClientRects().length > 0 && e.placeholder);
        return { seen: all.length, cut: all.flatMap((e) => { const hint = e.placeholder; 
          const note = getComputedStyle(e, "::placeholder").color === "rgba(0, 0, 0, 0)" ? e.parentElement.querySelector(".search-hint") : null;
          if (note) return note.textContent === hint && note.getClientRects().length > 0 && note.scrollWidth <= note.clientWidth ? [] : [hint + ": no note"];
          e.removeAttribute("maxlength"); e.value = hint;
          const over = e.tagName === "TEXTAREA" ? e.scrollHeight - e.clientHeight : e.scrollWidth - e.clientWidth;
          return over > 1 ? [hint + ": " + over + " px"] : []; }) }; })()`);
      seen += r.seen;
      cut.push(...r.cut.map((c) => `${width}: ${c}`));
    }
    expect(seen).toBeGreaterThan(0);
    expect(cut).toEqual([]);
  });
});

describe("the position form", () => {
  it.each(WIDTHS)("stays inside its card at %i px", async (width) => {
    await openHtml(browser, "", show(SCENES.position!), "position", { width });
    const past = await browser.evaluate<string[]>(`(() => { document.querySelectorAll("#root details").forEach((d) => { d.open = true; });
      const card = document.querySelector(".ws-bill-card"); const edge = card.getBoundingClientRect().right - parseFloat(getComputedStyle(card).paddingRight) - 1;
      return [...card.querySelectorAll("input, textarea, button, .md-editor")].filter((e) => e.getClientRects().length > 0 && e.getBoundingClientRect().right > edge + 1).map((e) => e.outerHTML.slice(0, 80)); })()`);
    expect(past).toEqual([]);
  });
});

describe("the lobbying entry's fields", () => {
  it.each(WIDTHS)("fill their columns with even gaps at %i px", async (width) => {
    await openHtml(browser, "", show(SCENES.entry!), "entry", { width, css: ".lob-all { display: block !important; }" });
    const m = await browser.evaluate<{ wide: string[]; gaps: number[]; over: number }>(`(() => {
      const box = (e) => e.getBoundingClientRect();
      const fields = [...document.querySelectorAll("#root .field")].filter((f) => f.getClientRects().length > 0);
      const wide = fields.filter((f) => f.classList.contains("grow")).filter((f) => Math.abs(box(f).width - box(f.querySelector("input")).width) > 1).map((f) => f.textContent);
      const tops = [...new Set(fields.map((f) => Math.round(box(f).top)))].sort((a, b) => a - b);
      const gaps = tops.slice(1).map((t, i) => t - Math.max(...fields.filter((f) => Math.round(box(f).top) === tops[i]).map((f) => Math.round(box(f).bottom))));
      return { wide, gaps, over: document.documentElement.scrollWidth - innerWidth };
    })()`);
    expect(m.wide).toEqual([]);
    expect(Math.max(...m.gaps) - Math.min(...m.gaps), m.gaps.join(" ")).toBeLessThanOrEqual(1);
    expect(m.over).toBeLessThanOrEqual(0);
  });
});
