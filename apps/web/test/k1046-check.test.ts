// K-1046: the site check finds each of its seven faults. Each fixture is a page in the site's own
// stylesheet broken on purpose in one way; the check must name that rule and that element, and a
// page with none of the faults must give no report at all.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { interact, LAYOUT, legislatureMenus, ready, resize, type Fault } from "./k1046-check";
import { runDir } from "./tmp-setup";

// Each fixture loads a page and acts on it as a reader does: CI's 15 s a test, here too.
vi.setConfig({ testTimeout: 15_000 });

let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 30_000);
afterAll(() => browser?.close());

const css = siteCss();
// A menu as MenuSelect draws one: a button that opens a listbox in the site's .sel look (the drop
// keyframes), whose options slide one highlight (data-glide on the list). Each fixture can take away
// one part.
const MENU_SCRIPT = (opts: { glide: boolean; animate: boolean; options: string[] }) => `
  for (const sel of document.querySelectorAll(".sel[data-fixture]")) {
    const b = sel.querySelector("button");
    b.addEventListener("click", () => {
      if (sel.querySelector("ul")) { sel.querySelector("ul").remove(); b.setAttribute("aria-expanded", "false"); return; }
      const ul = document.createElement("ul");
      ul.setAttribute("role", "listbox");
      ${opts.animate ? "" : 'ul.style.animation = "none";'}
      for (const label of ${JSON.stringify(opts.options)}) {
        const li = document.createElement("li"); li.setAttribute("role", "option"); li.textContent = label; ul.append(li);
        ${opts.glide ? 'li.addEventListener("mouseenter", () => ul.setAttribute("data-glide", "on"));' : ""}
      }
      sel.append(ul); b.setAttribute("aria-expanded", "true");
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") { sel.querySelector("ul")?.remove(); b.setAttribute("aria-expanded", "false"); } });
  }`;
const menu = (label: string, current: string) =>
  `<div class="sel" data-fixture=""><button type="button" aria-haspopup="listbox" aria-expanded="false" aria-label="${label}"><span class="sel-sizer"><span class="sel-current">${current}</span></span></button></div>`;

async function check(body: string, width: number, opts: { script?: string; interactive?: boolean; menus?: boolean } = {}): Promise<Fault[]> {
  const file = join(mkdtempSync(join(runDir(), "k1046c-")), "page.html");
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>${body}<script>${opts.script ?? ""}</script></body></html>`);
  await resize(browser, width);
  await browser.send("Page.navigate", { url: pathToFileURL(file).href });
  await ready(browser);
  const faults = await browser.evaluate<Fault[]>(LAYOUT);
  if (opts.interactive) faults.push(...(await interact(browser)));
  if (opts.menus) faults.push(...(await legislatureMenus(browser)));
  return faults;
}
const rules = (faults: Fault[]) => [...new Set(faults.map((f) => f.rule))].sort();
const of = (faults: Fault[], rule: number) => faults.filter((f) => f.rule === rule);

const CLEAN = `<main class="page"><div class="head"><div><h1>Energy storage siting</h1></div></div>
  <p>Concerning the siting of clean energy storage facilities and interconnection to the bulk electric system, as amended by the House Committee on Environment and Energy.</p>
  <table class="t"><thead><tr><th>Bill</th><th>Title</th></tr></thead><tbody><tr><td>HB 1000</td><td>Concerning tenant protections in manufactured housing communities</td></tr></tbody></table>
  <label class="check"><input type="checkbox"> Only bills that moved this week</label>
  <span class="date-pick on"><input class="date-field" type="date" aria-label="Last action from"><button type="button" class="date-pick-btn" aria-label="Choose a date">▦</button></span>
  ${menu("Position", "Support")}
</main>`;

describe("the check reports nothing on a sound page", () => {
  it.each([320, 1440])("at %i px, with its menu opened, a box ticked and the focus moved", async (width) => {
    const faults = await check(CLEAN, width, { interactive: true, menus: true, script: MENU_SCRIPT({ glide: true, animate: true, options: ["Support", "Oppose unless amended", "Monitor"] }) });
    expect(faults).toEqual([]);
  });
});

describe("each rule finds its fault", () => {
  it("1: a page that scrolls sideways, and an element past the window's edge", async () => {
    const faults = await check(`<main class="page"><p>Short.</p><div id="wide" style="width: 560px; height: 20px; background: var(--line)"></div></main>`, 375);
    expect(rules(faults)).toEqual([1]);
    expect(of(faults, 1).map((f) => f.el)).toEqual(expect.arrayContaining(["page", "div#wide"]));
    expect(of(faults, 1)[0]!.detail).toMatch(/scrolls sideways/);
  });

  it("1: a closed <details> paints nothing past the window; the same content open does", async () => {
    const wide = `<div id="drop" style="width: 520px; background: var(--raised)">Alexandria Papadopoulos-Whitfield</div>`;
    expect(await check(`<main class="page"><details><summary>Account</summary>${wide}</details></main>`, 375)).toEqual([]);
    const open = await check(`<main class="page"><details open><summary>Account</summary>${wide}</details></main>`, 375);
    expect(rules(open)).toEqual([1]);
    expect(open.map((f) => f.el)).toContain('div#drop "Alexandria Papadopoulos-Whitfield"');
  });

  it("1: a menu that opens past the window", async () => {
    const faults = await check(
      `<main class="page" style="display: flex; justify-content: flex-end"><details class="m" style="position: relative"><summary>Account</summary><div role="menu" id="am" style="position: absolute; right: 0; width: 520px; animation: drop 120ms; background: var(--raised)"><a role="menuitem" href="#" style="display: block; text-align: right">Your workspaces</a><a role="menuitem" href="#" style="display: block; text-align: right">Account</a></div></details></main>`,
      375,
      { interactive: true, script: `document.querySelectorAll("#am a").forEach((a) => a.addEventListener("mouseenter", () => document.getElementById("am").setAttribute("data-glide", "on")));` },
    );
    expect(rules(faults)).toEqual([1]);
    expect(faults[0]).toMatchObject({ el: expect.stringContaining("Account"), detail: expect.stringMatching(/opens past the window/) });
  });

  it("2: text cut with no ellipsis", async () => {
    const faults = await check(`<main class="page"><p id="cut" style="width: 120px; white-space: nowrap; overflow: hidden">Great Lakes Utility Coalition of Michigan</p></main>`, 1280);
    expect(rules(faults)).toEqual([2]);
    expect(faults[0]).toMatchObject({ el: expect.stringContaining("p#cut"), detail: expect.stringMatching(/cut with no ellipsis/) });
  });

  it("2: the same text with an ellipsis passes", async () => {
    const faults = await check(`<main class="page"><p style="width: 120px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis">Great Lakes Utility Coalition of Michigan</p></main>`, 1280);
    expect(faults).toEqual([]);
  });

  it("2: text that runs over its neighbour", async () => {
    const faults = await check(`<main class="page"><div><p id="a">Third reading, passed</p><p id="b" style="margin-top: -1.6em; margin-left: 40px">Referred to Rules</p></div></main>`, 1280);
    expect(rules(faults)).toEqual([2]);
    expect(faults[0]!.detail).toMatch(/runs over/);
  });

  it("2: a word broken that would fit on its own line", async () => {
    const faults = await check(`<main class="page"><p id="w" style="width: 220px; word-break: break-all">Concerning the regulation of utilities and other services</p></main>`, 1280);
    expect(rules(faults)).toEqual([2]);
    expect(faults[0]!.detail).toMatch(/breaks inside "/);
  });

  it("2: a word wider than its box may break", async () => {
    const faults = await check(`<main class="page"><p style="width: 60px; overflow-wrap: break-word">Featherstonehaugh</p></main>`, 1280);
    expect(faults).toEqual([]);
  });

  it("3: a native select, check box in the browser's look, and a native title tooltip", async () => {
    const faults = await check(
      `<main class="page"><select id="s"><option>Washington</option></select><input id="c" type="checkbox" style="appearance: auto"><input id="d" type="date" aria-label="From"><span id="t" title="Assigned to Marcus Member">MM</span></main>`,
      1440,
      { interactive: true },
    );
    expect(rules(faults)).toEqual([3]);
    expect(of(faults, 3).map((f) => f.el)).toEqual(expect.arrayContaining([expect.stringContaining("select#s"), expect.stringContaining("input#c"), expect.stringContaining("input#d"), expect.stringContaining('span "Assigned to Marcus Member"')]));
  });

  it("4: a legislature menu on a feed with no All legislatures", async () => {
    const options = ["Washington State Legislature", "Oregon Legislative Assembly", "California State Legislature"];
    const faults = await check(`<main class="page">${menu("Legislature", "Washington State Legislature")}</main>`, 1440, { menus: true, script: MENU_SCRIPT({ glide: true, animate: true, options }) });
    expect(rules(faults)).toEqual([4]);
    const fine = await check(`<main class="page">${menu("Legislature", "All legislatures")}</main>`, 1440, { menus: true, script: MENU_SCRIPT({ glide: true, animate: true, options: ["All legislatures", ...options] }) });
    expect(fine).toEqual([]);
  });

  it("5: a menu whose options do not glide, and a tab row with no glide", async () => {
    const faults = await check(
      `<main class="page">${menu("Owner", "Owner")}<div role="tablist" id="tabs"><button role="tab" aria-selected="true">Summary</button><button role="tab">Text</button></div></main>`,
      1440,
      { interactive: true, script: MENU_SCRIPT({ glide: false, animate: true, options: ["Assign to me", "Unassign"] }) },
    );
    expect(rules(faults)).toEqual([5]);
    expect(of(faults, 5).map((f) => f.el)).toEqual(expect.arrayContaining([expect.stringContaining("Owner"), expect.stringContaining("div#tabs")]));
  });

  it("6: ticking a box that moves its neighbour, and a control that moves when focused", async () => {
    const faults = await check(
      `<style>label.grow:has(:checked) { padding-left: 6px; } #f:focus { margin-left: 4px; }</style><main class="page"><label class="grow"><input type="checkbox" id="x"> Only moved bills</label><p>After the box</p><button id="f" type="button" class="btn">Save</button><p>After the button</p></main>`,
      1440,
      { interactive: true },
    );
    expect(rules(faults)).toEqual([6]);
    expect(of(faults, 6).some((f) => /ticking it moves/.test(f.detail))).toBe(true);
    expect(of(faults, 6).some((f) => /focusing it moves/.test(f.detail) && f.el.includes("button#f"))).toBe(true);
  });

  it("6: a scroll box that scrolls to show the focus, and a closed details, move nothing", async () => {
    const faults = await check(
      `<main class="page"><div class="box scroll-x" style="width: 300px"><table class="t" style="width: 900px"><tbody><tr><td>HB 1000</td><td style="width: 700px">Concerning tenant protections</td><td><button type="button" class="btn small">Remove</button></td></tr></tbody></table></div>
        <details><summary>More</summary><p style="margin-left: 40px">Hidden words</p></details><p>After</p></main>`,
      375,
      { interactive: true },
    );
    expect(faults).toEqual([]);
  });

  it("6: a sentence that rewords itself as it comes into view is not blamed on the menu beside it", async () => {
    const faults = await check(
      `<main class="page"><div style="height: 1400px"></div><section id="panel"><p>To ask your own question, <a href="#">sign in</a> and choose a model.</p>${menu("Task", "Overview")}</section></main>`,
      1440,
      {
        interactive: true,
        script: MENU_SCRIPT({ glide: true, animate: true, options: ["Overview", "Weekly brief"] }) +
          `new IntersectionObserver((e) => { if (e[0].isIntersecting) setTimeout(() => { document.querySelector("#panel p").innerHTML = 'No saved answer for this preset yet; <a href="#">sign in</a> to generate one.'; }, 60); }).observe(document.getElementById("panel"));`,
      },
    );
    expect(faults).toEqual([]);
  });

  it("7: a menu that opens with no transition, and a hidden bar whose words show", async () => {
    const faults = await check(
      `<main class="page">${menu("List", "List")}<div class="bar" style="visibility: hidden; padding: 8px"><span>3 bills selected</span><span style="visibility: visible">Assign owner</span></div>
        <details id="nl" style="margin-top: 40px"><summary class="btn">New list</summary><form style="animation: none"><input type="text" aria-label="Name"><button type="submit" class="btn">Create</button></form></details></main>`,
      1440,
      { interactive: true, script: MENU_SCRIPT({ glide: true, animate: false, options: ["Energy priorities", "Water rights"] }) },
    );
    expect(rules(faults)).toEqual([7]);
    expect(of(faults, 7).some((f) => /opens with no transition/.test(f.detail))).toBe(true);
    expect(of(faults, 7).some((f) => f.el.includes("Assign owner") && /inside a hidden/.test(f.detail))).toBe(true);
    expect(of(faults, 7).some((f) => f.el.includes("New list") && /form opens with no transition/.test(f.detail))).toBe(true);
  });
});
