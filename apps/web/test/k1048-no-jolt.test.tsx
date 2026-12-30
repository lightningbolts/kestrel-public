// K-1048 (decision 0915): parts that swap in place move once, with no jolt. The real TopicAlerts,
// rendered on the server and hydrated by React in headless Chrome with the site's stylesheet; the
// frame check (k1048-frames.ts) records where the "Lists" heading under it sits on the page in every
// frame while Build alert, Cancel, Save, Edit, and Remove run, and fails on a step back or a jump.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { runDir } from "./tmp-setup";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { bundle, GO_ON, holdAt, isMoving, oneMove, record, stills, type Frame } from "./k1048-frames";
import { TopicAlerts } from "@/app/w/[ws]/settings/alerts/TopicAlerts";
import { DiffView } from "@/components/DiffView";
import type { TopicAlert } from "@/lib/data/topicAlerts";

const alert = (n: number, q: string): TopicAlert => ({
  key: `00000000-0000-4000-8000-00000000000${n}`,
  said: `Tell me when a bill on ${q} is introduced in Michigan`,
  q,
  text: false,
  places: ["mi"],
  types: ["bill.introduced"],
  channels: ["in_app"],
  on: true,
});
const ALERTS: Record<string, TopicAlert[]> = {
  three: [alert(1, "energy storage"), alert(2, "prior authorization"), alert(3, "broadband")],
  one: [alert(1, "energy storage")],
  none: [],
};

// The browser side: the same alerts, and actions that answer at once as the server's would. Like the
// real actions (revalidatePath), each one that changes something sends the page new `alerts` props:
// once with its answer and again part way through the motion that follows.
const ENTRY = `
import { createElement as h, useState } from "react";
import { hydrateRoot } from "react-dom/client";
import { TopicAlerts } from "@/app/w/[ws]/settings/alerts/TopicAlerts";
const root = document.getElementById("root");
let server = JSON.parse(root.dataset.alerts);
let setAlerts = () => {};
function App() {
  const [alerts, set] = useState(server);
  setAlerts = set;
  return h(TopicAlerts, { alerts, freePlan: false, actions });
}
const refresh = () => { setTimeout(() => setAlerts(server.slice()), 0); setTimeout(() => setAlerts(server.slice()), 100); };
let n = 0;
const actions = {
  preview: async () => ({ ok: true, preview: { count: 2, examples: [
    { id: "b1", identifier: "HB 4012", title: "Energy storage siting", place: "mi", href: "#b1" },
    { id: "b2", identifier: "SB 233", title: "Storage tax credit", place: "mi", href: "#b2" },
  ] } }),
  save: async (key, f) => {
    const alert = { key: key ?? "10000000-0000-4000-8000-00000000000" + ++n, on: true,
      said: f.get("said"), q: f.get("q"), text: f.get("text") === "on", places: f.getAll("place"), types: f.getAll("event"), channels: f.getAll("channel") };
    server = server.some((x) => x.key === alert.key) ? server.map((x) => (x.key === alert.key ? alert : x)) : [...server, alert];
    refresh();
    return { ok: true, message: "Saved.", alert };
  },
  setOn: async (key, on) => { server = server.map((x) => (x.key === key ? { ...x, on } : x)); refresh(); return { ok: true, message: "Done.", alert: server.find((x) => x.key === key) }; },
  remove: async (key) => { server = server.filter((x) => x.key !== key); refresh(); return { ok: true, message: "Removed." }; },
};
hydrateRoot(root, h(App));
document.body.dataset.ready = "1";
`;

// Item 6: a text comparison with workspace notes (components/DiffView.tsx), hydrated.
const DIFF = {
  from: { id: "a", label: "Original Bill" },
  to: { id: "b", label: "Substitute Bill" },
  hunks: [{ segments: [["=", "The board shall "], ["-", "consider"], ["+", "adopt"], ["=", " rules."]], old_at: [2, 30], new_at: [2, 31] }],
  wordsAdded: 1,
  wordsRemoved: 1,
};
const DIFF_ENTRY = `
import { createElement as h } from "react";
import { hydrateRoot } from "react-dom/client";
import { DiffView } from "@/components/DiffView";
const root = document.getElementById("root");
const props = JSON.parse(root.dataset.props);
const notes = { list: [], canEdit: true, add: async () => ({}), remove: async () => {} };
hydrateRoot(root, h(DiffView, { ...props, notes }));
document.body.dataset.ready = "1";
`;

let script = "";
let diffScript = "";
let browser: Browser;
beforeAll(async () => {
  script = await bundle(ENTRY);
  diffScript = await bundle(DIFF_ENTRY, { stubs: ["@/lib/actions/workspace"] });
  browser = await launch();
}, 60_000);
afterAll(() => browser?.close());

const css = siteCss();
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function open(which: keyof typeof ALERTS, width = 1440, opts: { theme?: "light" | "dark"; reduceMotion?: boolean } = {}): Promise<void> {
  const alerts = ALERTS[which]!;
  const none = async () => ({ ok: false as const, message: "" });
  const app = renderToString(createElement(TopicAlerts, { alerts, freePlan: false, actions: { preview: none, save: none, setOn: none, remove: none } }));
  const json = JSON.stringify(alerts).replace(/&/g, "&amp;").replace(/"/g, "&quot;");
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>
    <main class="page"><div class="ws-area"><h1>Alerts</h1><section><h2>Topic alerts</h2><div id="root" data-alerts="${json}">${app}</div></section>
    <section><h2 id="lists">Lists</h2>${"<p>Alerts for the bills on each list you follow.</p>".repeat(30)}</section></div></main>
    <script>${script.replace(/<\/script/g, "<\\/script")}</script></body></html>`;
  const file = join(mkdtempSync(join(runDir(), "k1048-")), "page.html");
  writeFileSync(file, html);
  await browser.open(pathToFileURL(file).href, { width, theme: opts.theme ?? "dark", reduceMotion: opts.reduceMotion });
  await browser.until(`document.body.dataset.ready === "1"`);
}

/** Page script: click the button whose text is `text` inside `scope`. */
const click = (text: string, scope = "#root") =>
  `[...document.querySelector(${JSON.stringify(scope)}).querySelectorAll("button")].find((b) => b.textContent.trim() === ${JSON.stringify(text)}).click();`;
const row = (n: number) => `#root .topic-list > li:nth-child(${n})`;

/** Opens the editor from the first example sentence, and waits for it and its preview to settle. */
async function build(): Promise<Frame[]> {
  await browser.evaluate(`(() => { document.querySelector(".topic-try .btn.link").click(); return true; })()`);
  await wait(50);
  const frames = await record(browser, "#lists", click("Build alert"));
  await settle();
  return frames;
}
async function settle(): Promise<void> {
  // The preview answers 450 ms after an editor opens, and its examples unfold.
  await browser.until(`(!document.querySelector(".topic-editor") || document.querySelector(".topic-preview-answer:not([aria-busy])")) && !(${isMoving})`);
}
function expectOneMove(frames: Frame[], dir: "down" | "up"): void {
  expect(oneMove(frames)).toEqual([]);
  const moved = frames.at(-1)!.y - frames[0]!.y;
  expect(dir === "down" ? moved : -moved, JSON.stringify(frames.map((f) => Math.round(f.y)))).toBeGreaterThan(20);
}

describe("the frame check itself", () => {
  const f = (ys: number[]) => ys.map((y, i) => ({ t: i * 16, y }));
  it("passes one smooth move, either way", () => {
    expect(oneMove(f([778, 800, 900, 1100, 1250, 1261, 1261]))).toEqual([]);
    expect(oneMove(f([1261, 1200, 1000, 800, 780, 778]))).toEqual([]);
  });
  it("fails the measured faults: a drop before the climb, a fold past the end, and a jump", () => {
    expect(oneMove(f([778, 655, 700, 900, 1261]))[0]).toMatch(/against its direction/);
    expect(oneMove(f([1261, 1000, 655, 655, 700, 778]))[0]).toMatch(/against its direction/);
    expect(oneMove(f([400, 300, 300, 300]))[0]).toMatch(/first frame/);
    expect(oneMove(f([400, 420, 400]), { still: true })[0]).toMatch(/came back/);
  });
});

// K-1206: a frame that fell just after the start showed 1 px up, then 2 px down: a row's borders came
// whole in one frame. A frame rarely falls there, so these are held at exact times.
describe.each([1440, 375])("from the very start at %i px", (width) => {
  const TIMES = [0, 0.01, 0.05, 0.2, 0.5, 1, 2, 4, 8, 16, 32, 64, 128, 200, 219.9];
  const removing = async (n: number) => {
    await browser.evaluate(`(() => { ${click("Remove", row(n))} return true; })()`);
    await wait(50);
  };
  const cases: [string, keyof typeof ALERTS, () => Promise<unknown>, string, 1 | -1][] = [
    ["Build alert", "three", () => browser.evaluate(`(() => { document.querySelector(".topic-try .btn.link").click(); return new Promise((r) => setTimeout(() => r(true), 50)); })()`), click("Build alert"), 1],
    ["Save", "three", build, click("Save alert"), -1],
    ["Cancel", "three", build, click("Cancel"), -1],
    ["Edit", "three", async () => undefined, click("Edit", row(2)), 1],
    ["Remove the first", "three", () => removing(1), click("Remove", row(1)), -1],
    ["Remove the last", "three", () => removing(3), click("Remove", row(3)), -1],
    ["Remove the only one", "one", () => removing(1), click("Remove", row(1)), -1],
    ["the first one saved", "none", build, click("Save alert"), -1],
  ];
  it.each(cases)("%s: nothing steps back or comes in one frame", async (_name, which, ready, act, dir) => {
    await open(which, width);
    await ready();
    const ys = (await stills(browser, "#lists", act, TIMES)).map((f) => f.y);
    const path = ys.map((y) => y.toFixed(2)).join(" ");
    // Held at the start, it is where it was; from there each time is further on. Layout rounds each box to 1/64 px.
    expect(Math.abs(ys[1]! - ys[0]!), path).toBeLessThan(0.2);
    for (let i = 2; i < ys.length; i++) expect((ys[i]! - ys[i - 1]!) * dir, path).toBeGreaterThan(-0.2);
    expect((ys.at(-1)! - ys[0]!) * dir, path).toBeGreaterThan(20);
    // And as the motion ends, the last frame hands over to the resting page with no step. (An editor
    // that has opened goes on to unfold its preview.)
    if (dir === 1) return;
    await wait(500);
    const rest = await browser.evaluate<number>(`document.querySelector("#lists").getBoundingClientRect().top + scrollY`);
    expect(Math.abs(rest - ys.at(-1)!), `${path} | ${rest}`).toBeLessThan(1);
  });
});

describe.each([1440, 375])("topic alerts at %i px move once", (width) => {
  it("Build alert: the sentence box gives way to the editor in one move down", async () => {
    await open("three", width);
    expectOneMove(await build(), "down");
  });

  it("Cancel: the editor gives way to the sentence box in one move up, and the box takes focus", async () => {
    await open("three", width);
    await build();
    expectOneMove(await record(browser, "#lists", click("Cancel")), "up");
    expect(await browser.evaluate<string>(`document.activeElement.tagName`)).toBe("TEXTAREA");
  });

  it("Save: the editor folds while the new row grows, in one move up, and the row takes focus", async () => {
    await open("three", width);
    await build();
    expectOneMove(await record(browser, "#lists", click("Save alert")), "up");
    expect(await browser.evaluate<number>(`document.querySelectorAll("#root .topic-list > li").length`)).toBe(4);
    expect(await browser.evaluate<string>(`document.activeElement.closest("li")?.dataset.topicKey ?? ""`)).toMatch(/^10000000-/);
  });

  it("Edit: the row folds while the editor unfolds, in one move down", async () => {
    await open("three", width);
    expectOneMove(await record(browser, "#lists", click("Edit", row(2))), "down");
    expect(await browser.evaluate<string>(`document.activeElement.type`)).toBe("text");
  });

  it("Save and Cancel on an edited alert: the row grows back while the editor folds, in one move up", async () => {
    for (const button of ["Save alert", "Cancel"]) {
      await open("three", width);
      await browser.evaluate(`(() => { ${click("Edit", row(2))} return true; })()`);
      await settle();
      expectOneMove(await record(browser, "#lists", click(button)), "up");
      expect(await browser.evaluate<string>(`document.activeElement.closest("li")?.dataset.topicKey ?? ""`)).toBe(ALERTS.three![1]!.key);
    }
  });

  it("Remove: the row folds away in one move up; it takes no keys or clicks and is not read out, and focus moves on", async () => {
    await open("three", width);
    await browser.evaluate(`(() => { ${click("Remove", row(2))} return true; })()`);
    await wait(50);
    await holdAt(browser, click("Remove", row(2)), 60);
    const leaving = await browser.evaluate<{ inert: boolean; hidden: string | null } | null>(`(() => { const li = document.querySelector('[data-topic-key="${ALERTS.three![1]!.key}"]'); return li ? { inert: li.inert, hidden: li.getAttribute("aria-hidden") } : null; })()`);
    expect(leaving).toEqual({ inert: true, hidden: "true" });
    expect(await browser.evaluate<string>(`document.activeElement.closest("li")?.dataset.topicKey ?? ""`)).toBe(ALERTS.three![2]!.key);
    await browser.evaluate(`(() => { ${GO_ON} return true; })()`);
    await browser.until(`!(${isMoving})`);
    await wait(100);
    expect(await browser.evaluate<number>(`document.querySelectorAll("#root .topic-list > li").length`)).toBe(2);
    // And measured from the start, on a fresh page.
    await open("three", width);
    await browser.evaluate(`(() => { ${click("Remove", row(2))} return true; })()`);
    await wait(50);
    expectOneMove(await record(browser, "#lists", click("Remove", row(2))), "up");
  });

  it("the last alert removed and the first one saved: the empty note and the list trade places in one move", async () => {
    await open("one", width);
    await browser.evaluate(`(() => { ${click("Remove", row(1))} return true; })()`);
    await wait(50);
    expectOneMove(await record(browser, "#lists", click("Remove", row(1))), "up");
    expect(await browser.evaluate<string>(`document.querySelector("#root .empty")?.textContent ?? ""`)).toMatch(/No topic alerts yet/);
    expect(await browser.evaluate<string>(`document.activeElement.tagName`)).toBe("TEXTAREA");
    await open("none", width);
    await build();
    expectOneMove(await record(browser, "#lists", click("Save alert")), "up");
    expect(await browser.evaluate<boolean>(`!document.querySelector("#root .empty")`)).toBe(true);
  });

  it("a new preview keeps the old examples, dimmed, until the new ones come, so the buttons do not jump", async () => {
    await open("three", width);
    await build();
    const frames = await record(browser, ".topic-buttons", `const q = document.querySelector(".topic-editor input[type=text]");
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(q, q.value + " grid"); q.dispatchEvent(new Event("input", { bubbles: true }));`, 900);
    expect(oneMove(frames, { still: true })).toEqual([]);
  });
});

// Review of K-1048: the six defects, each with a check that failed first.
const has = (key: string) => `!!document.querySelector('[data-topic-key="${key}"]')`;
const focusKey = `document.activeElement.closest("li")?.dataset.topicKey ?? document.activeElement.tagName + ":" + (document.activeElement.type ?? "")`;
const K = (n: number) => ALERTS.three![n - 1]!.key;
/** Opens the "Remove …?" question on row `key`, so the next click on its Remove sends it. */
const ask = (key: string) => `(() => { ${click("Remove", `[data-topic-key="${key}"]`)} return true; })()`;
const confirm = (key: string) => click("Remove", `[data-topic-key="${key}"]`);

describe.each([1440, 375])("review at %i px", (width) => {
  it("1. new props part way through a fold keep the row folding until its own fold ends", async () => {
    await open("three", width);
    await browser.evaluate(ask(K(2)));
    await wait(50);
    // The props without the row arrive at 0 and 100 ms, while its fold is held: the row is still there, folding.
    await holdAt(browser, confirm(K(2)), 100);
    await wait(300);
    const mid = await browser.evaluate<{ there: boolean; folding: boolean }>(`(() => { const li = document.querySelector('[data-topic-key="${K(2)}"]'); return { there: !!li, folding: !!li && li.className.includes("k-shrink") }; })()`);
    expect(mid).toEqual({ there: true, folding: true });
    await browser.evaluate(`(() => { ${GO_ON} return true; })()`);
    await browser.until(`!(${isMoving})`);
    await wait(100);
    expect(await browser.evaluate<boolean>(has(K(2)))).toBe(false);
    expect(await browser.evaluate<number>(`document.querySelectorAll("#root .topic-list > li").length`)).toBe(2);
  });

  it("2. two removals close together: each row leaves by its own fold", async () => {
    await open("three", width);
    await browser.evaluate(ask(K(2)));
    await browser.evaluate(ask(K(3)));
    await wait(50);
    // Row 2 at 0 ms and row 3 at 120 ms; when row 2's fold ends (about 220 ms), row 3 is still folding.
    const frames = await record(browser, "#lists", `${confirm(K(2))} setTimeout(() => { ${confirm(K(3))} }, 120);`, 700);
    expect(oneMove(frames)).toEqual([]);
    await open("three", width);
    await browser.evaluate(ask(K(2)));
    await browser.evaluate(ask(K(3)));
    await wait(50);
    // Row 3 is held part way as row 2 leaves: it is still there, and it leaves when its own fold ends.
    await holdAt(browser, confirm(K(2)), 120);
    await holdAt(browser, confirm(K(3)), 120);
    const fold = (key: string) => `document.querySelector('[data-topic-key="${key}"]').getAnimations().forEach((a) => a.play());`;
    await browser.evaluate(`(() => { ${fold(K(2))} return true; })()`);
    await browser.until(`!${has(K(2))}`);
    await wait(150);
    expect(await browser.evaluate<boolean>(`${has(K(3))} && document.querySelector('[data-topic-key="${K(3)}"]').className.includes("k-shrink")`)).toBe(true);
    await browser.evaluate(`(() => { ${fold(K(3))} return true; })()`);
    await browser.until(`!${has(K(3))}`);
    expect(await browser.evaluate<number>(`document.querySelectorAll("#root .topic-list > li").length`)).toBe(1);
  });

  it("3. Build alert again while the last editor folds: it opens once that has gone, and nothing is left locked", async () => {
    await open("three", width);
    await build();
    await holdAt(browser, click("Cancel"), 60);
    // Enter in the sentence box as it grows back.
    await browser.evaluate(`(() => { ${GO_ON} const t = document.querySelector(".topic-say textarea"); t.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); return true; })()`);
    await browser.until(`document.activeElement.closest(".topic-editor")`);
    await settle();
    const m = await browser.evaluate<{ editors: number; focus: string; locked: number; folding: number }>(`({ editors: document.querySelectorAll(".topic-editor").length,
      focus: document.activeElement.closest(".topic-editor") ? "editor" : document.activeElement.tagName,
      locked: [...document.querySelectorAll("#root .topic-list button")].filter((b) => b.textContent.trim() === "Edit" && b.disabled).length,
      folding: document.querySelectorAll(".k-folding").length })`);
    expect(m).toEqual({ editors: 1, focus: "editor", locked: 0, folding: 0 });
    // And it still closes.
    await browser.evaluate(`(() => { ${click("Cancel")} return true; })()`);
    await browser.until(`document.querySelectorAll(".topic-editor").length === 0`);
  });

  it("4. focus after a removal skips the row being edited and rows on their way out", async () => {
    await open("three", width);
    await browser.evaluate(`(() => { ${click("Edit", row(2))} return true; })()`);
    await settle();
    // Row 3 removed: the row before it is being edited, so focus goes to row 1.
    await browser.evaluate(ask(K(3)));
    await wait(50);
    await browser.evaluate(`(() => { ${confirm(K(3))} return true; })()`);
    await browser.until(`!${has(K(3))}`);
    expect(await browser.evaluate<string>(focusKey)).toBe(K(1));
    // Row 1 removed: no other row is left on the page, so the open editor's first field.
    await wait(100);
    await browser.evaluate(ask(K(1)));
    await wait(50);
    await browser.evaluate(`(() => { ${confirm(K(1))} return true; })()`);
    await browser.until(`!${has(K(1))}`);
    expect(await browser.evaluate<boolean>(`!!document.activeElement.closest(".topic-editor") && document.activeElement.type === "text"`)).toBe(true);
  });

  it("5. reversing part way: Cancel while Edit still moves turns every part back from where it is", async () => {
    await open("three", width);
    await holdAt(browser, click("Edit", row(2)), 80);
    const frames = await record(browser, "#lists", `${GO_ON} ${click("Cancel")}`, 600);
    expect(oneMove(frames)).toEqual([]);
    // The row coming back starts at the opacity it had, not at nothing or at full.
    await open("three", width);
    await holdAt(browser, click("Edit", row(2)), 40);
    const o = await browser.evaluate<number[]>(`new Promise((r) => { const li = document.querySelector('[data-topic-key="${K(2)}"]'); const before = +getComputedStyle(li).opacity;
      ${GO_ON} ${click("Cancel")} requestAnimationFrame(() => r([before, +getComputedStyle(li).opacity])); })`);
    expect(Math.abs(o[1]! - o[0]!), JSON.stringify(o)).toBeLessThan(0.25);
    expect(o[0]).toBeGreaterThan(0.05);
    expect(o[0]).toBeLessThan(0.95);
  });
});

describe("the sentence box's examples", () => {
  const LINES = `(() => { const p = document.querySelector(".topic-try"); const tops = [...p.querySelectorAll("button")].map((b) => Math.round(b.getBoundingClientRect().top));
    const seps = [...p.querySelectorAll(".topic-try-sep")].filter((s) => s.getClientRects().length > 0).length;
    // A dot at the start or end of a line: any visible separator whose line holds no example on one side.
    return { tops, seps, text: p.innerText }; })()`;
  it.each([320, 375, 768])("one example per line with no dots at %i px", async (width) => {
    await open("three", width);
    const m = await browser.evaluate<{ tops: number[]; seps: number; text: string }>(LINES);
    expect(new Set(m.tops).size, JSON.stringify(m)).toBe(3);
    expect(m.seps).toBe(0);
    expect(m.text).not.toMatch(/·/);
  });
  it("one line with dots where they fit (1440 px)", async () => {
    await open("three", 1440);
    const m = await browser.evaluate<{ tops: number[]; seps: number; text: string }>(LINES);
    expect(new Set(m.tops).size).toBe(1);
    expect(m.seps).toBe(2);
  });
});

describe("6. Add note reopened before the form has gone", () => {
  async function openDiff(): Promise<void> {
    const none = async () => ({}) as never;
    const app = renderToString(createElement(DiffView, { ...(DIFF as never as Parameters<typeof DiffView>[0]), notes: { list: [], canEdit: true, add: none, remove: async () => undefined } }));
    const json = JSON.stringify(DIFF).replace(/&/g, "&amp;").replace(/"/g, "&quot;");
    const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>
      <main class="page"><div id="root" data-props="${json}">${app}</div></main><script>${diffScript.replace(/<\/script/g, "<\\/script")}</script></body></html>`;
    const file = join(mkdtempSync(join(runDir(), "k1048-")), "page.html");
    writeFileSync(file, html);
    await browser.open(pathToFileURL(file).href, { width: 1024 });
    await browser.until(`document.body.dataset.ready === "1"`);
  }
  const type = (text: string) => `(() => { const t = document.querySelector(".hunk-note-form:not([inert]) textarea, .hunk-note-form textarea");
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(t, ${JSON.stringify(text)}); t.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`;
  const live = `(() => { const forms = [...document.querySelectorAll(".hunk-note-form")].filter((f) => !f.closest("[inert]"));
    const t = forms[0]?.querySelector("textarea"); return { forms: forms.length, value: t?.value ?? null, focused: !!t && document.activeElement === t }; })()`;

  it("gives a new, empty form with focus in it; the note typed before Cancel is gone", async () => {
    await openDiff();
    await browser.evaluate(`(() => { ${click("Add note")} return true; })()`);
    await wait(400);
    await browser.evaluate(type("A note I did not mean to keep"));
    // Add note again while the form's fold is held part way.
    await holdAt(browser, click("Cancel"), 80);
    await browser.evaluate(`(() => { ${click("Add note")} return true; })()`);
    await browser.until(`${live}.focused`);
    expect(await browser.evaluate(live)).toEqual({ forms: 1, value: "", focused: true });
    await browser.evaluate(`(() => { ${GO_ON} return true; })()`);
    await browser.until(`!(${isMoving})`);
    await wait(100);
    expect(await browser.evaluate<number>(`document.querySelectorAll(".hunk-note-form").length`)).toBe(1);
    expect(await browser.evaluate(live)).toEqual({ forms: 1, value: "", focused: true });
  });
});

describe("reduced motion", () => {
  it("nothing glides: each swap lands in one step", async () => {
    await open("three", 1440, { reduceMotion: true });
    for (const act of [click("Edit", row(2)), click("Cancel")]) {
      const frames = await record(browser, "#lists", act, 300);
      const places = new Set(frames.map((f) => Math.round(f.y)));
      expect(places.size, [...places].join(" → ")).toBeLessThanOrEqual(2);
      await settle();
    }
  });
});
