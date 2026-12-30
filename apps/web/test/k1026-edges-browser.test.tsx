// K-1026 (decision 0897), read in headless Chrome with the site's own stylesheet: a sideways
// scroller fades only at an edge with more to see, with a mask that needs no background colour, so
// a white band and the paper both show no strip; no fade without overflow, with reduced motion, in
// print, or in forced colours; an open menu is never masked. The search dialog's bill row: the shade
// spans the row with Track inside it, 12 px from the right, never over the title, 44 px tall on a
// phone, and Track's hover shows on the shaded row.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { SearchList } from "@/components/SearchDialog";
import type { SearchGroup } from "@/lib/search";
import { runDir } from "./tmp-setup";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => "/" }));

let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 30_000);
afterAll(() => browser?.close());

const css = siteCss();
async function show(body: string, width: number, opts: { theme?: "light" | "dark"; reduceMotion?: boolean } = {}): Promise<void> {
  const file = join(mkdtempSync(join(runDir(), "k1026-")), "page.html");
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>${body}</body></html>`);
  await browser.open(pathToFileURL(file).href, { width, ...opts });
}

const cells = (n: number, w: string) => Array.from({ length: n }, (_, i) => `<td style="min-width:${w}">Cell ${i + 1}</td>`).join("");
const table = (n: number, w: string) => `<table class="t"><thead><tr>${cells(n, w).replace(/td/g, "th")}</tr></thead><tbody><tr>${cells(n, w)}</tr></tbody></table>`;
/** Two scrollers on the paper band and two on the white band: one fits, one overflows. */
const bands = (extra = "") => `<div class="bands">
  <section><div class="k-wrap"><div class="scroll-x" id="paper-fit">${table(2, "40px")}</div><div class="scroll-x" id="paper-wide">${table(8, "140px")}</div></div></section>
  <section><div class="k-wrap"><div class="scroll-x" id="white-fit">${table(2, "40px")}</div><div class="scroll-x" id="white-wide">${table(8, "140px")}</div>${extra}</div></section>
</div>`;

type Edge = { l: string; r: string; mask: string; bg: string; overflow: string; fits: boolean };
async function edge(id: string, scroll?: "middle" | "end"): Promise<Edge> {
  return browser.evaluate<Edge>(`(async () => {
    const e = document.getElementById(${JSON.stringify(id)});
    const max = e.scrollWidth - e.clientWidth;
    ${scroll === "middle" ? "e.scrollLeft = max / 2;" : scroll === "end" ? "e.scrollLeft = max;" : ""}
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const s = getComputedStyle(e);
    return { l: s.getPropertyValue("--scroll-fade-l").trim(), r: s.getPropertyValue("--scroll-fade-r").trim(),
             mask: s.maskImage, bg: s.backgroundImage, overflow: s.overflowX, fits: e.scrollWidth <= e.clientWidth };
  })()`);
}

describe("sideways scroller edges", () => {
  it.each(["light", "dark"] as const)("never fades or paints a table that fits, on either band (%s)", async (theme) => {
    await show(bands(), 768, { theme });
    for (const id of ["paper-fit", "white-fit"]) {
      const e = await edge(id);
      expect(e.fits).toBe(true);
      expect([e.l, e.r]).toEqual(["0px", "0px"]);
      expect(e.bg).toBe("none");
    }
  });

  it.each(["light", "dark"] as const)("fades only the side with more to see (%s)", async (theme) => {
    await show(bands(), 375, { theme });
    for (const id of ["paper-wide", "white-wide"]) {
      expect(await edge(id)).toMatchObject({ l: "0px", r: "24px", bg: "none", fits: false });
      expect((await edge(id)).mask).toContain("linear-gradient");
      expect(await edge(id, "middle")).toMatchObject({ l: "24px", r: "24px" });
      expect(await edge(id, "end")).toMatchObject({ l: "24px", r: "0px" });
    }
  });

  it("has no fade with reduced motion, and keeps the scrollbar", async () => {
    await show(bands(), 375, { reduceMotion: true });
    expect(await edge("white-wide")).toMatchObject({ l: "0px", r: "0px", mask: "none", overflow: "auto" });
  });

  it.each([
    ["print", { media: "print" }],
    ["forced colours", { features: [{ name: "forced-colors", value: "active" }] }],
  ])("has no fade in %s", async (_, media) => {
    await show(bands(), 375);
    await browser.send("Emulation.setEmulatedMedia", media);
    expect((await edge("white-wide")).mask).toBe("none");
    await browser.send("Emulation.setEmulatedMedia", { media: "", features: [] });
  });

  it("never masks an open menu inside a scroller", async () => {
    await show(bands(), 375);
    await browser.evaluate(`(() => { const m = document.createElement("div"); m.className = "pick-menu"; m.textContent = "Menu"; document.getElementById("white-wide").append(m); return true; })()`);
    expect((await edge("white-wide")).mask).toBe("none");
  });
});

const groups: SearchGroup[] = [
  {
    kind: "bills",
    label: "Bills",
    items: [
      {
        kind: "bills",
        id: "b1",
        href: "/bills/wa/2025-2026/hb-1427",
        number: "ESSB 5001",
        title: "Concerning the uniform commercial building energy performance standards and the timing of their enforcement",
        context: "Washington, 2025-2026, In committee, last action Dec 20, 2026",
      },
      { kind: "bills", id: "b2", href: "/bills/wa/2025-2026/hb-1428", number: "HB 1428", title: "Short title", context: "Washington" },
    ],
  },
  { kind: "legislators", label: "Legislators", items: [{ kind: "legislators", id: "p1", href: "/people/p1", title: "Ann Lee", context: "Senator" }] },
];

function dialog(active: number): string {
  const list = renderToStaticMarkup(
    <SearchList
      id="s"
      groups={groups}
      text="energy"
      shownQ="energy"
      active={active}
      onActive={() => undefined}
      onCloseClick={() => undefined}
      onAsk={() => undefined}
      listRef={{ current: null }}
      loading={false}
      workspace={null}
    />,
  );
  return `<dialog open class="modal search">${list}</dialog>`;
}

type RowBox = { shadeLeft: number; shadeRight: number; rowRight: number; otherRight: number; trackLeft: number; trackRight: number; trackTop: number; trackBottom: number; shadeTop: number; shadeBottom: number; titleRight: number; trackH: number; trackW: number; shade: string };

describe("Track in the search results", () => {
  for (const theme of ["light", "dark"] as const) {
    it.each([320, 375, 768, 1440])(`keeps Track inside the shade and off the title at %i px (${theme})`, async (width) => {
      await show(dialog(0), width, { theme });
      const m = await browser.evaluate<RowBox>(`(() => {
        const row = document.querySelector(".search-row");
        const opt = row.querySelector(".search-option").getBoundingClientRect();
        const other = document.querySelectorAll(".search-group")[1].querySelector(".search-option").getBoundingClientRect();
        const track = row.querySelector(".search-act .btn").getBoundingClientRect();
        const title = row.querySelector(".search-title").getBoundingClientRect();
        return { shadeLeft: opt.left, shadeRight: opt.right, rowRight: row.getBoundingClientRect().right, otherRight: other.right,
                 trackLeft: track.left, trackRight: track.right, trackTop: track.top, trackBottom: track.bottom,
                 shadeTop: opt.top, shadeBottom: opt.bottom, titleRight: title.right, trackH: track.height, trackW: track.width,
                 shade: getComputedStyle(row.querySelector(".search-option")).backgroundColor };
      })()`);
      expect(m.shade).not.toMatch(/rgba\(0, 0, 0, 0\)|transparent/);
      // The bill row's shade reaches the same right edge as every other row.
      expect(Math.abs(m.shadeRight - m.otherRight)).toBeLessThan(0.5);
      expect(Math.abs(m.shadeRight - m.rowRight)).toBeLessThan(0.5);
      expect(m.shadeRight - m.trackRight).toBeGreaterThanOrEqual(8);
      expect(m.trackTop).toBeGreaterThanOrEqual(m.shadeTop);
      expect(m.trackBottom).toBeLessThanOrEqual(m.shadeBottom);
      expect(m.titleRight).toBeLessThanOrEqual(m.trackLeft);
      if (width < 768) expect(Math.min(m.trackH, m.trackW)).toBeGreaterThanOrEqual(44);
    });
  }

  it("shows Track's hover on the shaded row", async () => {
    await show(dialog(0), 1440);
    const at = await browser.evaluate<{ x: number; y: number; before: string }>(`(() => {
      const t = document.querySelector(".search-act .btn"); const r = t.getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + r.height / 2, before: getComputedStyle(t).backgroundColor };
    })()`);
    await browser.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: at.x, y: at.y, pointerType: "mouse" });
    const after = await browser.evaluate<{ track: string; shade: string }>(`new Promise((r) => setTimeout(() => r({
      track: getComputedStyle(document.querySelector(".search-act .btn")).backgroundColor,
      shade: getComputedStyle(document.querySelector(".search-row .search-option")).backgroundColor }), 250))`);
    expect(after.track).not.toBe(at.before);
    expect(after.track).not.toBe(after.shade);
  });
});
