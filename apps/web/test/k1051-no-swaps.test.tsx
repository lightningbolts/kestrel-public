// K-1051 (decision 0919): no part of a page swaps in one frame. Each place docs/tasks/K-1048.md listed,
// as the real component, rendered on the server and hydrated in headless Chrome at 1440 and 375 px.
// The frame check (k1048-frames.ts) records the heading under it in every animation frame.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { framesIn, GO_ON, holdAt, oneMove, reach, record, startOf, stills, type Frame } from "./k1048-frames";
import { cleanUp, openScene, pageScript, type PageOpts } from "./k1051-page";
import { LOBBY, NOTES, STATES, VIEWS } from "./k1051-scenes";

vi.mock("@/lib/actions/workspace", () => ({}));
vi.mock("@/lib/actions/savedViews", () => ({ changeViewAction: async () => undefined }));

vi.setConfig({ testTimeout: 30_000 });

let script = "";
let browser: Browser;
beforeAll(async () => {
  script = await pageScript();
  browser = await launch();
}, 60_000);
afterAll(() => {
  browser?.close();
  cleanUp();
});
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const open = (name: string, opts: PageOpts = {}) => openScene(browser, script, name, opts);
const run = (js: string) => browser.evaluate(`(() => { ${js}; return true; })()`);

/** Page script: click the first enabled button (or menu option) that reads `text`, outside a leaving part. */
const click = (text: string, scope = "#root") =>
  `[...document.querySelector(${JSON.stringify(scope)}).querySelectorAll("button, [role=option]")].find((b) => !b.closest("[inert]") && b.textContent.trim().startsWith(${JSON.stringify(text)})).click();`;
/** Page script: open the menu of the field `name` and take the option that starts with `text`, once the menu shows it (not in the fading copy of a menu just closed). */
const choose = (name: string, text: string) =>
  `{ const box = document.querySelector('input[name="${name}"]').parentElement; box.querySelector("[aria-haspopup]").click();
    const take = () => { const o = [...box.querySelectorAll("[role=option]")].find((x) => !x.closest("[inert]") && x.textContent.trim().startsWith(${JSON.stringify(text)})); if (o) o.click(); else requestAnimationFrame(take); };
    requestAnimationFrame(take); }`;
const send = (value: unknown) => `k1051.set(${JSON.stringify(value)});`;
const type = (selector: string, text: string) => `{ const t = document.querySelector(${JSON.stringify(selector)});
  Object.getOwnPropertyDescriptor(t.constructor.prototype, "value").set.call(t, ${JSON.stringify(text)}); t.dispatchEvent(new Event("input", { bubbles: true })); }`;
const focused = () => browser.evaluate<string>(`(document.activeElement.textContent || document.activeElement.name || document.activeElement.tagName).trim()`);
/** The notes a reader sees: one that waits for the server folded away does not count. */
const notesShown = () => browser.evaluate<number>(`[...document.querySelectorAll(".hunk-note")].filter((e) => e.getClientRects().length > 0).length`);
const moved = (f: Frame[]) => Math.round(f.at(-1)!.y - f[0]!.y);

/** One move, in the direction named, and nothing in its middle or at its end jumps either. */
function one(frames: Frame[], dir: "down" | "up" | "still"): void {
  const path = frames.map((f) => Math.round(f.y)).join(" ");
  expect(oneMove(frames, { still: dir === "still" }), path).toEqual([]);
  if (dir === "still") return;
  const total = moved(frames);
  expect(dir === "down" ? total : -total, path).toBeGreaterThan(3);
  // No jump in any frame, not only the first: a menu's choice comes some frames after the act.
  noJump(frames, Math.abs(total));
  // Settled well before the record ends, and the last step is no snap: nothing moves after the motion.
  // Both times run from the start of the motion, which a busy machine puts some frames after the act (K-1206).
  const start = startOf(frames);
  const late = frames.filter((f) => f.t - start > 385).map((f) => f.y);
  expect(Math.max(...late) - Math.min(...late), path).toBeLessThan(1);
  const last = frames.filter((f) => f.t - start > 140 && f.t - start < 385);
  for (let i = 1; i < last.length; i++)
    expect(Math.abs(last[i]!.y - last[i - 1]!.y), path).toBeLessThanOrEqual(Math.max(2.5, Math.abs(total) / 8) * framesIn(last[i]!.t - last[i - 1]!.t));
}
/** No step is a jump over `far`: at most 0.6 of it, or, where frames were dropped, what the motion covers in that time. */
function noJump(frames: Frame[], far: number): void {
  const path = frames.map((f) => `${Math.round(f.y)}@${Math.round(f.t)}`).join(" ");
  for (let i = 1; i < frames.length; i++)
    expect(Math.abs(frames[i]!.y - frames[i - 1]!.y), path).toBeLessThan(far * Math.max(0.6, reach(frames[i]!.t - frames[i - 1]!.t) + 0.05));
}
const swap = (act: string, ms = 600) => record(browser, "#below", act, ms);
/** Press a button that asks first (K-1067), and wait for its dialog. */
async function askFirst(text: string, scope: string): Promise<void> {
  await run(click(text, scope));
  await browser.until(`document.querySelector("dialog[data-confirm][open]")`);
  await wait(250);
}
const yes = (text: string) => click(text, "dialog[data-confirm]");
/** Any part on its way out part way through: none may take a click, a key, or focus, or be read out. */
const LEAVING = `[...document.querySelectorAll("#root [data-ghost], #root .k-shrink, #root .k-shrink-x")].map((e) => e.inert && e.getAttribute("aria-hidden") === "true")`;
async function leaving(act: string, ms = 70): Promise<void> {
  const parts = await browser.evaluate<boolean[]>(`new Promise((r) => { ${act} setTimeout(() => r(${LEAVING}), ${ms}); })`);
  expect(parts.length).toBeGreaterThan(0);
  expect(parts.every(Boolean)).toBe(true);
}
/** `there` then `back` part way: the marker never goes past either end and lands where it began. */
async function turnsBack(there: string, back: string): Promise<void> {
  const frames = await swap(`${there} setTimeout(() => { ${back} }, 90);`, 800);
  const ys = frames.map((f) => f.y);
  const path = ys.map(Math.round).join(" ");
  expect(Math.abs(ys.at(-1)! - ys[0]!), path).toBeLessThanOrEqual(1);
  // The turn itself is no jump: no step is near the whole of the way it had come.
  const far = Math.max(...ys.map((y) => Math.abs(y - ys[0]!)));
  if (far > 10) noJump(frames, far);
  expect(await browser.evaluate<number>(`document.querySelectorAll("#root [data-ghost], #root [data-moving]").length`)).toBe(0);
}

describe.each([1440, 375])("at %i px", (width) => {
  // K-1067 (decision 0931): the question is a dialog over the page, so nothing on the page moves at all.
  describe("1. the confirm question", () => {
    const row = "#root tbody tr:nth-child(2)";
    const name = "Alexandria Montgomery-Fitzgerald";
    const dialogClick = (text: string) => click(text, "dialog[data-confirm]");
    const boxes = () => browser.evaluate<string>(`JSON.stringify([...document.querySelectorAll("#root th, #root td, #root button")].map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); }))`);
    it("opens in the middle of the screen with the focus on Cancel, and moves nothing, open or closed", async () => {
      await open("confirm", { width });
      const before = await boxes();
      one(await swap(`${click("Remove", row)} ${send(["Pat Lee", name, "Sam Roe"])}`), "still");
      expect(await focused()).toBe("Cancel");
      expect(await boxes()).toBe(before);
      // The page beside the scrollbar, whose room html always keeps (scrollbar-gutter): a fixed box fills it.
      const off = await browser.evaluate<number[]>(`(() => { const r = document.querySelector("dialog[data-confirm]").getBoundingClientRect(); const page = document.body.appendChild(Object.assign(document.createElement("div"), { style: "position:fixed;inset:0;visibility:hidden" })).getBoundingClientRect(); document.body.lastElementChild.remove(); return [r.x + r.width / 2 - page.x - page.width / 2, r.y + r.height / 2 - page.y - page.height / 2]; })()`);
      for (const d of off) expect(Math.abs(d)).toBeLessThanOrEqual(1);
      one(await swap(dialogClick("Cancel")), "still");
      expect(await browser.evaluate<number>(`document.querySelectorAll("dialog[data-confirm]").length`)).toBe(0);
      expect(await focused()).toBe("Remove");
      expect(await boxes()).toBe(before);
    });
    // K-1076: the reader saw the dialog open half empty, fill in and change size. Every frame from the
    // press on has the same words at the same size, for a long line and a short one.
    const FRAMES = (act: string, ms = 700) => `new Promise((done) => { ${act} const a = []; const t0 = performance.now(); const tick = () => { const d = document.querySelector("dialog[data-confirm]"); if (d) a.push(Math.round(d.getBoundingClientRect().height) + "|" + d.innerText.replace(/\\s+/g, " ") + "|" + d.querySelectorAll(".sk, [disabled]").length); performance.now() - t0 < ${ms} ? requestAnimationFrame(tick) : done(a); }; requestAnimationFrame(tick); })`;
    it.each([
      [2, /will delete 3 positions/, "3"],
      [3, /No positions will be deleted/, "0"],
    ])("opens whole, with every word and one size from the first frame (row %i)", async (n, words, drop) => {
      await open("ask", { width });
      const frames = await browser.evaluate<string[]>(FRAMES(click("Remove", `#root tbody tr:nth-child(${n})`)));
      expect(frames.length).toBeGreaterThan(5);
      expect(new Set(frames).size, [...new Set(frames)].join("\n")).toBe(1);
      expect(frames[0]).toMatch(words);
      expect(frames[0]).toMatch(/\|0$/);
      expect(await browser.evaluate<string>(`new FormData(document.querySelector("#root tbody tr:nth-child(${n}) form")).get("drop")`)).toBe(drop);
    });
    const tick = (n: number) => `document.querySelectorAll("[data-bulk-row]")[${n}].click();`;
    it("a bulk removal reads ahead as bills are ticked, so its dialog opens whole at once", async () => {
      await open("bulk-remove", { width });
      await run(`k1051.wait = 300; ${tick(0)} ${tick(1)}`);
      await wait(900);
      const frames = await browser.evaluate<string[]>(FRAMES(click("Remove from list"), 300));
      expect(frames.length).toBeGreaterThan(5);
      expect(new Set(frames).size, [...new Set(frames)].join("\n")).toBe(1);
      expect(frames[0]).toMatch(/deletes 4 positions/);
      expect(await browser.evaluate<string>(`new FormData(document.querySelector("#bulk-x")).get("dropPositions")`)).toBe("4");
    });
    it("a bulk removal pressed before the answer waits on its button, and still opens whole", async () => {
      await open("bulk-remove", { width });
      await run(`k1051.wait = 400; ${tick(2)} setTimeout(() => ${click("Remove from list").replace(/;$/, "")}, 30);`);
      await wait(200);
      expect(await browser.evaluate<number>(`document.querySelectorAll("dialog[data-confirm]").length`)).toBe(0);
      expect(await browser.evaluate<string | null>(`document.querySelector('[value="remove"]').getAttribute("aria-busy")`)).toBe("true");
      const frames = await browser.evaluate<string[]>(FRAMES("", 700));
      expect(new Set(frames).size, [...new Set(frames)].join("\n")).toBe(1);
      expect(frames[0]).toMatch(/Remove 1 bill from this list\? No positions will be deleted/);
    });
    it("a new selection while the answer is on its way opens nothing", async () => {
      await open("bulk-remove", { width });
      await run(`k1051.wait = 300; ${tick(0)} setTimeout(() => { ${click("Remove from list")} }, 30); setTimeout(() => { ${tick(1)} }, 120);`);
      await wait(1100);
      expect(await browser.evaluate<number>(`document.querySelectorAll("dialog[data-confirm]").length`)).toBe(0);
    });
    it("the Track menu waits for its names on the button, and opens once at its full size", async () => {
      const MENU = (act: string, ms: number) => `new Promise((done) => {
        ${act}; const seen = []; const t0 = performance.now();
        const tick = () => {
          const m = document.querySelector(".pick-menu"), b = document.querySelector(".pick > button");
          if (m) seen.push(m.offsetWidth + "x" + m.offsetHeight + " " + m.innerText);
          else if (b.getAttribute("aria-busy") === "true") seen.push("busy");
          performance.now() - t0 < ${ms} ? requestAnimationFrame(tick) : done(seen);
        };
        requestAnimationFrame(tick);
      })`;
      const PRESS = `document.querySelector(".pick > button").click()`;
      await open("pick-menu", { width });
      const states = [...new Set(await browser.evaluate<string[]>(MENU(`k1051.wait = 300; ${PRESS}`, 900)))];
      expect(states.length, states.join("\n")).toBe(2);
      expect(states[0]).toBe("busy");
      expect(states[1]).toMatch(/Client A bills[\s\S]*Main[\s\S]*Watchlist/);
      expect(await browser.evaluate<string>(`document.activeElement.textContent`)).toBe("Client A bills");
      // A load that failed opens it to say so.
      await open("pick-menu", { width });
      const failed = [...new Set(await browser.evaluate<string[]>(MENU(`k1051.wait = 200; k1051.answer = "fail"; ${PRESS}`, 700)))];
      expect(failed.length, failed.join("\n")).toBe(2);
      expect(failed[1]).toContain("Your lists did not load");
    });
    it.each([["ok", /HB 1[\s\S]*HB 2/], ["fail", /could not|did not|again/i]] as const)("the bell pressed before its alerts are read waits, and opens once (%s)", async (answer, words) => {
      const SEEN = `new Promise((done) => {
        k1051.wait = 400; k1051.answer = "${answer}"; document.querySelector(".bell-button").click();
        const seen = []; const t0 = performance.now();
        const tick = () => {
          const p = document.querySelector(".bell-panel"), b = document.querySelector(".bell-button");
          const now = p ? p.offsetWidth + "x" + p.offsetHeight + " " + p.innerText : b.getAttribute("aria-busy") === "true" ? "busy" : null;
          if (now && seen.at(-1) !== now) seen.push(now);
          performance.now() - t0 < 1300 ? requestAnimationFrame(tick) : done(seen);
        };
        requestAnimationFrame(tick);
      })`;
      await open("bell", { width });
      const seen = await browser.evaluate<string[]>(SEEN);
      expect(seen.length, seen.join("\n")).toBe(2);
      expect(seen[0]).toBe("busy");
      expect(seen[1]).toMatch(words);
      expect(await browser.evaluate<boolean>(`document.querySelector(".bell-panel").contains(document.activeElement)`)).toBe(true);
    });
    it("Escape closes it, and a second press opens it again", async () => {
      await open("confirm", { width });
      await run(click("Remove", row));
      await wait(300);
      await browser.key("Escape");
      await wait(400);
      expect(await browser.evaluate<number>(`document.querySelectorAll("dialog[data-confirm]").length`)).toBe(0);
      expect(await focused()).toBe("Remove");
      await run(click("Remove", row));
      await wait(300);
      expect(await focused()).toBe("Cancel");
    });
    it("Delete all saved chats asks the same way", async () => {
      await open("chats", { width });
      const before = await boxes();
      one(await swap(click("Delete all")), "still");
      expect(await focused()).toBe("Cancel");
      expect(await boxes()).toBe(before);
      one(await swap(dialogClick("Cancel")), "still");
      expect(await focused()).toBe("Delete all");
    });
  });

  describe("2. the editor", () => {
    it.each(["editor", "short"])("Write and Preview change height in one move, either way (%s)", async (scene) => {
      await open(scene, { width });
      const there = await swap(click("Preview"));
      expect(Math.abs(moved(there))).toBeGreaterThan(20);
      one(there, moved(there) > 0 ? "down" : "up");
      const back = await swap(click("Write"));
      one(back, moved(back) > 0 ? "down" : "up");
      expect(await browser.evaluate<string>(`document.querySelector("textarea").getAttribute("style") ?? ""`)).toBe("");
    });
    it("turns back part way, and the pane leaving takes nothing", async () => {
      await open("editor", { width });
      await turnsBack(click("Preview"), click("Write"));
      await leaving(click("Preview"));
      expect(await focused()).not.toBe("body");
    });
    if (width > 640)
      it("Side by side: the field narrows as its preview comes, and widens again", async () => {
        await open("editor", { width });
        const f = await swap(click("Side by side"));
        expect(oneMove(f)).toEqual([]);
        const w = await browser.evaluate<number[]>(`new Promise((done) => { const at = () => document.querySelector("#root textarea").getBoundingClientRect().width; const a = [at()];
          ${click("Write")} const t0 = performance.now(); const tick = () => { a.push(at()); performance.now() - t0 < 500 ? requestAnimationFrame(tick) : done(a); }; requestAnimationFrame(tick); })`);
        const total = w.at(-1)! - w[0]!;
        expect(total).toBeGreaterThan(100);
        expect(w[1]! - w[0]!, w.map(Math.round).join(" ")).toBeLessThan(total / 3);
      });
  });

  describe("3. the comparison", () => {
    it("a note that arrives grows in, and one that is gone folds away", async () => {
      await open("diff", { width });
      one(await swap(send([NOTES[0], { ...NOTES[0], id: "n3", body: "A third note." }, NOTES[1]])), "down");
      await leaving(send([NOTES[0], NOTES[1]]));
      await wait(500);
      one(await swap(send([NOTES[1]])), "up");
      one(await swap(send([])), "up");
      one(await swap(send([NOTES[0]])), "down");
    });
    it("Save note: the form folds while the note joins, in one move", async () => {
      await open("diff-none", { width });
      await run(click("Add note"));
      await wait(400);
      await run(type(".hunk-note-form textarea", "Kept for the hearing."));
      one(await swap(click("Save note"), 800), "up");
      expect(await browser.evaluate<string>(`document.querySelector(".hunk-note").textContent`)).toMatch(/Kept for the hearing/);
    });
    it("Delete note: the row folds as it is sent, stays gone, and comes back on a refusal", async () => {
      await open("diff", { width });
      await askFirst("Delete note", ".hunk-note:nth-child(2)");
      one(await swap(yes("Delete")), "up");
      expect(await notesShown()).toBe(1);
      // A slow answer: the row has folded before the new props come.
      await open("diff", { width });
      await askFirst("Delete note", ".hunk-note:nth-child(1)");
      one(await swap(`k1051.wait = 380; ${yes("Delete")}`, 900), "up");
      expect(await notesShown()).toBe(1);
      await open("diff", { width });
      await askFirst("Delete note", ".hunk-note:nth-child(1)");
      // The refusal is held until the row has folded, however slow the machine: it folds as it is sent.
      await run(`k1051.answer = "refuse"; k1051.held = new Promise((r) => { window.refuse = r; }); ${yes("Delete")}`);
      const shownNotes = `[...document.querySelectorAll(".hunk-note")].filter((e) => e.getClientRects().length > 0).length`;
      await browser.until(`${shownNotes} === 1`, 10_000);
      await run(`window.refuse()`);
      await browser.until(`${shownNotes} === 2`, 10_000);
      expect(await browser.evaluate<string>(`document.querySelector(".hunk-note").textContent`)).toMatch(/does not allow/);
    });
    it("Show unchanged words opens and closes in one move, turns back, and keeps focus on its button", async () => {
      await open("diff", { width });
      const show = `document.querySelector(".fold-btn").focus(); ${click("Show")}`;
      one(await swap(show), "down");
      expect(await focused()).toBe("Hide unchanged words");
      one(await swap(click("Hide unchanged words")), "up");
      await turnsBack(click("Show"), click("Hide unchanged words"));
      await leaving(click("Show"));
    });
  });

  describe("4. the position form", () => {
    const pick = (text: string) => choose("grade", text);
    it("the condition and drafts open and fold in one move, and turn back", async () => {
      await open("position", { width });
      await run(`document.querySelector("#root details").open = true`);
      await browser.until(`document.querySelector("#root .pos-form").getClientRects().length > 0 && document.getAnimations().length === 0`);
      one(await swap(pick("Support if"), 700), "down");
      const sent = `new FormData(document.querySelector(".pos-form")).has("condition")`;
      expect(await browser.evaluate<boolean>(sent)).toBe(true);
      // On its way out it is no part of the form, as when it is gone, and takes no click, key, or focus.
      await holdAt(browser, pick("Neutral"), 80);
      expect(await browser.evaluate<boolean>(sent)).toBe(false);
      const parts = await browser.evaluate<boolean[]>(LEAVING);
      expect(parts.length).toBeGreaterThan(0);
      expect(parts.every(Boolean)).toBe(true);
      await run(GO_ON);
      await browser.until(`!document.querySelector("#root .pos-when")`);
      // Fully open before it folds: the menu takes a few frames, and a part still opening grows on in them (K-1220).
      await run(pick("Support if"));
      await browser.until(`${sent} && !document.querySelector("#root .k-grow")`);
      one(await swap(pick("Neutral"), 700), "up");
    });
  });

  describe("5. the lobbying entry", () => {
    const pick = (text: string) => choose("expenseKind", text);
    it("nothing moves as the page loads", async () => {
      await open("entry", { width, before: `window.ys = []; const t0 = performance.now(); (function f() { const e = document.querySelector("#below"); if (e) ys.push(e.getBoundingClientRect().top + scrollY); if (performance.now() - t0 < 700) requestAnimationFrame(f); })(); window.first = document.querySelector("#below").getBoundingClientRect().top + scrollY;` });
      await wait(700);
      const ys = await browser.evaluate<number[]>(`[first, ...ys]`);
      expect(Math.max(...ys) - Math.min(...ys), ys.map(Math.round).join(" ")).toBeLessThanOrEqual(1);
    });
    it("Amount opens beside Description, or over it on a phone, and Place and Who attended under them", async () => {
      await open("entry", { width });
      const amount = await swap(pick("Travel"), 700);
      one(amount, width > 640 ? "still" : "down");
      expect(await browser.evaluate<boolean>(`document.querySelector("#lob-amount").required`)).toBe(true);
      const x = await browser.evaluate<number[]>(`new Promise((done) => { const at = () => document.querySelector("#lob-desc").getBoundingClientRect().left; const a = [at()];
        ${pick("No expense")} const t0 = performance.now(); const tick = () => { a.push(at()); performance.now() - t0 < 600 ? requestAnimationFrame(tick) : done(a); }; requestAnimationFrame(tick); })`);
      const steps = x.slice(1).map((v, i) => Math.abs(v - x[i]!));
      if (width > 640) {
        expect(Math.abs(x.at(-1)! - x[0]!)).toBeGreaterThan(60);
        expect(Math.max(...steps), x.map(Math.round).join(" ")).toBeLessThan(Math.abs(x.at(-1)! - x[0]!) / 3 + 1);
      }
      one(await swap(pick("Entertainment"), 700), "down");
      one(await swap(pick("Travel"), 700), "up");
    });
    it("a saved entry folds the expense fields away and sends them only while they are asked for", async () => {
      await open("entry", { width });
      await run(pick("Entertainment"));
      await wait(500);
      await run(type("#lob-amount", "20") + type("#lob-place", "Olympia"));
      const f = await swap(click("Add entry"), 800);
      expect(oneMove(f), f.map((x) => Math.round(x.y)).join(" ")).toEqual([]);
      expect(await browser.evaluate<string[]>(`sent`)).toContain("place");
      expect(await browser.evaluate<boolean>(`!document.querySelector("#lob-amount") && !document.querySelector("#lob-place")`)).toBe(true);
      expect(await browser.evaluate<string>(`document.querySelector("#root [role=status]").textContent`)).toBe("Entry added.");
    });
  });

  describe("6. the other lists and forms", () => {
    const role = (text: string) => `document.querySelector('.form-grid [aria-haspopup="listbox"]').click(); setTimeout(() => { ${click(text, ".form-grid")} }, 30);`;
    it.each(["invite", "invite-none"])("choosing Client guest opens the folder field (%s)", async (scene) => {
      await open(scene, { width });
      const there = await swap(role("Client guest"), 700);
      one(there, Math.abs(moved(there)) > 1 ? "down" : "still");
      const back = await swap(role("Viewer"), 700);
      one(back, Math.abs(moved(back)) > 1 ? "up" : "still");
      if (width < 641) expect(moved(there)).toBeGreaterThan(40);
    });
    it.each(["bulk", "bulk-limit"])("Add bills: the lines come, and the next answer's take their place (%s)", async (scene) => {
      await open(scene, { width });
      await run(type("#bills", "HB 1110"));
      one(await swap(click("Add bills"), 700), "down");
      await run(type("#bills", "HB 1110"));
      one(await swap(click("Add bills"), 700), "up");
    });
    it("Saved views: a new row grows in, a removed one folds, and the empty note trades places", async () => {
      await open("views", { width });
      one(await swap(send({ views: VIEWS.three, current: "q=x" })), "down");
      one(await swap(send({ views: VIEWS.two, current: "q=x" })), "up");
      await open("views-none", { width });
      const f = await swap(send({ views: VIEWS.two, current: "q=x" }));
      one(f, "down");
      const back = await swap(send({ views: VIEWS.none, current: "" }));
      one(back, "up");
      expect(moved(back)).toBe(-moved(f));
    });
    it.each([["rows", LOBBY], ["nothing found", { ...LOBBY, orgs: [], total: 0 }]])("Lobbying: the waiting block gives way to %s in one move", async (_what, data) => {
      await open("lobbying", { width, before: `window.fetch = () => new Promise((r) => { window.arrive = () => r({ ok: true, json: async () => (${JSON.stringify(data)}) }); });` });
      await browser.until(`window.arrive`);
      const f = await swap(`arrive();`, 700);
      expect(Math.abs(moved(f))).toBeGreaterThan(3);
      one(f, moved(f) > 0 ? "down" : "up");
      const h = await browser.evaluate<string>(`document.querySelectorAll("#lobbying-h").length + " " + document.querySelectorAll("#root [data-ghost]").length`);
      expect(h).toBe("1 0");
    });
    it("Lobbying: a Back that holds the section's height fills it at once, with nothing moving after", async () => {
      await open("lobbying", { width, before: `window.fetch = () => new Promise((r) => { window.arrive = () => r({ ok: true, json: async () => (${JSON.stringify(LOBBY)}) }); });`, css: "[data-held]{min-height:700px;box-sizing:border-box}" });
      await browser.until(`window.arrive`);
      await run(`arrive();`);
      await browser.until(`document.querySelector("#lobbying tbody tr")`);
      expect(await browser.evaluate<number>(`document.querySelectorAll("#lobbying [data-moving], #lobbying [data-ghost]").length`)).toBe(0);
    });
    it("Lobbying: a place with no source folds the section away in one move, and holds no height for a Back", async () => {
      await open("lobbying", { width, before: `window.fetch = () => new Promise((r) => { window.arrive = () => r({ ok: true, json: async () => (${JSON.stringify({ ...LOBBY, place: null, orgs: [], total: 0 })}) }); });` });
      await browser.until(`window.arrive`);
      one(await swap(`arrive();`, 700), "up");
      expect(await browser.evaluate<boolean>(`!document.querySelector("#lobbying")`)).toBe(true);
      expect(await browser.evaluate<number>(`JSON.parse(sessionStorage.getItem("k-held") ?? "{}")[location.pathname + location.search]?.b["bill-lobbying"] ?? -1`)).toBe(0);
    });
    it("Invitations: the answer comes, grows and goes in one move, and is read out", async () => {
      await open("invite", { width });
      const answer = (v: unknown) => `k1051.answer = ${JSON.stringify(v)}; ${type("#addresses", "pat@example.org")} ${click("Send invitations")}`;
      const sent = await swap(answer({ sent: ["a", "b"], failed: [] }), 800);
      one(sent, width < 641 ? "down" : "still");
      expect(await browser.evaluate<string>(`document.querySelector(".invite-status[role=status]").textContent`)).toBe("Invitation sent to 2 people.");
      const failed = [1, 2, 3].map((n) => ({ email: `p${n}@example.org`, reason: "Already a member" }));
      one(await swap(answer({ sent: ["a"], failed }), 800), "down");
      one(await swap(answer({ sent: ["a"], failed: [] }), 800), "up");
    });
    it("Other legislatures: the idle note comes and goes in one move", async () => {
      await open("others", { width });
      one(await swap(send(STATES.idle)), "down");
      one(await swap(send(STATES.busy)), "up");
    });
  });
});

// K-1206: a deleted note's fold ended 8 px short, and the page snapped up as it left. The frame check lets
// a last step of that size by, so the first and last instants are held and compared with the page at rest.
describe.each([1440, 375])("a row's fold starts and ends where the page rests, at %i px", (width) => {
  const more = [NOTES[0], { ...NOTES[0], id: "n3", body: "A third note." }, NOTES[1]];
  it.each([
    ["the first note leaves", "diff", send([NOTES[1]])],
    ["the last note leaves", "diff", send([NOTES[0]])],
    ["both notes leave", "diff", send([])],
    ["a note joins between", "diff", send(more)],
    ["the first note comes", "diff-none", send([NOTES[0]])],
    ["a view joins", "views", send({ views: VIEWS.three, current: "q=x" })],
    ["the last view leaves", "views", send({ views: VIEWS.two.slice(0, 1), current: "q=x" })],
    ["the first view leaves", "views", send({ views: VIEWS.two.slice(1), current: "q=x" })],
  ])("%s", async (_what, scene, act) => {
    await open(scene, { width });
    const [before, first, last] = (await stills(browser, "#below", act, [0, 219.99])).map((f) => f.y) as [number, number, number];
    await wait(100);
    await browser.until(`!document.querySelector("#root :is(.k-grow, .k-shrink)")`);
    const rest = await browser.evaluate<number>(`document.querySelector("#below").getBoundingClientRect().top + scrollY`);
    const path = [before, first, last, rest].join(" ");
    expect(Math.abs(first - before), path).toBeLessThan(0.5);
    expect(Math.abs(rest - last), path).toBeLessThan(0.5);
    expect(Math.abs(rest - before), path).toBeGreaterThan(3);
  });
});

// Whatever ends a motion leaves the final state (the review's first two findings).
describe("a motion cut short", () => {
  const media = (reduce: boolean) =>
    browser.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: "light" }, { name: "prefers-reduced-motion", value: reduce ? "reduce" : "no-preference" }] });
  const cuts: Record<string, () => Promise<unknown>> = {
    "reduced motion comes on": () => media(true),
    "the tab is hidden": () => run(`Object.defineProperty(document, "hidden", { configurable: true, get: () => true }); document.dispatchEvent(new Event("visibilitychange"))`),
  };
  /** No part is left between its two states: no copy, no moving box, nothing drawn yet inert. */
  const LEFT = `[...document.querySelectorAll("#root [data-ghost], #root .k-swap[data-moving], #root .md-panes[data-moving], #root .redline[data-moving], #root :is(.k-grow, .k-shrink, .k-grow-x, .k-shrink-x), #root [inert]")].filter((e) => e.getClientRects().length > 0).map((e) => e.outerHTML.slice(0, 120))`;
  const pick = (text: string) => `{ const b = document.querySelector('input[name="expenseKind"]').parentElement.querySelector("[aria-haspopup]"); b.click(); setTimeout(() => { [...document.querySelectorAll("#root [role=option]")].find((o) => o.textContent.startsWith("${text}")).click(); }, 30); }`;
  describe.each(Object.keys(cuts))("%s", (cut) => {
    it("the amount folding away is gone, and one opening is whole", async () => {
      for (const width of [1440, 375]) {
        await open("entry", { width });
        await run(pick("Travel"));
        await wait(600);
        await run(pick("No expense"));
        await wait(90);
        await cuts[cut]!();
        await wait(350);
        expect(await browser.evaluate<string[]>(LEFT)).toEqual([]);
        expect(await browser.evaluate<boolean>(`!document.querySelector("#lob-amount")`)).toBe(true);
        await open("entry", { width });
        await run(pick("Travel"));
        await wait(90);
        await cuts[cut]!();
        await wait(350);
        expect(await browser.evaluate<string[]>(LEFT)).toEqual([]);
        expect(await browser.evaluate<boolean>(`document.querySelector("#lob-amount").getBoundingClientRect().width > 100 && !document.querySelector("#lob-amount").disabled`)).toBe(true);
      }
    });
    it("a question leaves one Remove button, not two", async () => {
      await open("ask", { width: 1440 });
      await run(click("Remove", "#root tbody tr:nth-child(2)"));
      await wait(60);
      await cuts[cut]!();
      await wait(500);
      expect(await browser.evaluate<string>(`document.querySelector("[data-confirm-detail]").textContent`)).toMatch(/will delete 3 positions/);
      expect(await browser.evaluate<string[]>(LEFT)).toEqual([]);
      expect(await browser.evaluate<string[]>(`[...document.querySelectorAll("#root tbody tr:nth-child(2) button")].map((b) => b.textContent)`)).toEqual(["Remove"]);
      expect(await browser.evaluate<string[]>(`[...document.querySelectorAll("dialog[data-confirm] button")].map((b) => b.textContent)`)).toEqual(["Cancel", "Remove"]);
    });
    it.each([
      ["the editor", "editor", click("Preview")],
      ["unchanged words", "diff", click("Show")],
      ["the question", "confirm", click("Remove", "#root tbody tr:nth-child(2)")],
      ["a removed note", "diff", send([NOTES[1]])],
      ["a new view", "views", send({ views: VIEWS.three, current: "q=x" })],
    ])("%s is settled at once", async (_what, scene, act) => {
      await open(scene, { width: 1440 });
      await run(act);
      await wait(50);
      await cuts[cut]!();
      await wait(60);
      expect(await browser.evaluate<string[]>(LEFT)).toEqual([]);
    });
    it("a part turned back as it unfolds is gone", async () => {
      await open("unfold", { width: 1440 });
      await run(send("open"));
      await wait(110);
      await run(send("closing"));
      await wait(20);
      await cuts[cut]!();
      await wait(500);
      expect(await browser.evaluate<string>(`document.querySelector("#root").textContent`)).toBe("");
    });
  });
  it("a second press while a part folds back leaves it open, whole", async () => {
    await open("unfold", { width: 1440 });
    await run(`${send("open")} setTimeout(() => { ${send("closing")} }, 90); setTimeout(() => { ${send("open")} }, 130);`);
    await wait(700);
    expect(await browser.evaluate<number>(`document.querySelector("#root .k-unfold")?.getBoundingClientRect().height ?? 0`)).toBe(120);
  });
  it("the page can leave part way: nothing runs on, and nothing fails", async () => {
    await open("entry", { width: 1440, before: `window.faults = []; addEventListener("error", (e) => faults.push(e.message)); addEventListener("unhandledrejection", (e) => faults.push(String(e.reason)));` });
    await run(pick("Travel"));
    await wait(80);
    await run(`k1051root.unmount()`);
    await wait(400);
    expect(await browser.evaluate<string[]>(`[...faults, ...[...document.querySelectorAll("#root > :not(script)")].map((e) => e.outerHTML.slice(0, 80))]`)).toEqual([]);
  });
});

describe.each([1440, 375])("7. folds with no scripts at %i px", (width) => {
  const fold = (id: string) => `const s = document.querySelector("${id} summary"); s.focus(); s.click();`;
  it.each([["#fold-sources", "#under-sources"], ["#fold-filters", "#under-filters"], ["#fold-more", "#under-more"]])("%s opens and closes in one move", async (id, under) => {
    await openScene(browser, "", "folds", { width });
    one(await record(browser, under, fold(id)), "down");
    one(await record(browser, under, fold(id)), "up");
    const frames = await record(browser, under, `${fold(id)} setTimeout(() => { s.click(); }, 90);`, 700);
    expect(Math.abs(moved(frames))).toBeLessThanOrEqual(1);
  });
  it("ticking the box above an alert's choices opens them in one move, and the box stays where it was", async () => {
    await open("alertbox", { width });
    const tick = `const b = document.querySelector(".alert-on input"); b.focus(); b.click();`;
    one(await record(browser, "#below", tick), "down");
    one(await record(browser, "#below", tick), "up");
    one(await record(browser, ".alert-on input", tick), "still");
  });
  it("opening, a link inside takes focus at once; closing, none does", async () => {
    await openScene(browser, "", "folds", { width });
    expect(await browser.evaluate<string>(`(() => { ${fold("#fold-more")} document.querySelector("#action-3 a").focus(); return document.activeElement.textContent; })()`)).toMatch(/^Action 4/);
    await wait(400);
    const shut = await browser.evaluate<string>(`new Promise((r) => { ${fold("#fold-more")} setTimeout(() => { document.querySelector("#action-3 a").focus(); r(document.activeElement.tagName); }, 80); })`);
    expect(shut).toBe("SUMMARY");
  });
  it("nothing is clipped once it is open", async () => {
    await openScene(browser, "", "folds", { width });
    await run(fold("#fold-filters"));
    await wait(400);
    expect(await browser.evaluate<string>(`getComputedStyle(document.querySelector("#fold-filters"), "::details-content").overflow`)).toBe("visible");
  });
  it("a link to what a closed fold holds opens it at once and scrolls to it", async () => {
    await openScene(browser, "", "folds", { width, hash: "#action-11" });
    const m = await browser.evaluate<{ open: boolean; top: number; h: number }>(`(() => { const e = document.querySelector("#action-11"); const r = e.getBoundingClientRect(); return { open: e.closest("details").open, top: r.top, h: r.height }; })()`);
    expect(m.open).toBe(true);
    expect(m.top).toBeGreaterThanOrEqual(0);
    expect(m.top).toBeLessThan(812);
  });
  it("a fold opened by a script or the browser's find opens at once", async () => {
    await openScene(browser, "", "folds", { width });
    const f = await record(browser, "#under-more", `document.querySelector("#fold-more details").open = true;`, 300);
    expect(new Set(f.map((x) => Math.round(x.y))).size).toBe(2);
  });
});

describe("the lobbying entry without scripts", () => {
  it.each([1440, 375])("every expense field is in the page's form (%i px)", async (width) => {
    await openScene(browser, "", "entry", { width });
    expect(await browser.evaluate<number>(`document.querySelectorAll("#lob-amount, #lob-place, #lob-who").length`)).toBe(3);
    await browser.send("Emulation.setScriptExecutionDisabled", { value: true });
    try {
      await openScene(browser, "", "entry", { width });
      expect(await browser.evaluate<boolean>(`matchMedia("(scripting: none)").matches`)).toBe(true);
      expect(await browser.evaluate<boolean[]>(`["amount", "place", "who"].map((x) => document.querySelector("#lob-" + x).getClientRects().length > 0)`)).toEqual([true, true, true]);
    } finally {
      await browser.send("Emulation.setScriptExecutionDisabled", { value: false });
    }
  });
});

describe("reduced motion", () => {
  const once = (f: Frame[]) => expect(new Set(f.map((x) => Math.round(x.y))).size, f.map((x) => Math.round(x.y)).join(" ")).toBeLessThanOrEqual(2);
  it("each swap and fold lands in one step", async () => {
    const at = { width: 375, reduceMotion: true };
    await open("confirm", at);
    once(await swap(click("Remove", "#root tbody tr:nth-child(2)"), 300));
    await open("editor", at);
    once(await swap(click("Preview"), 300));
    await open("diff", at);
    once(await swap(click("Show"), 300));
    once(await swap(send([NOTES[0]]), 300));
    await open("views", at);
    once(await swap(send({ views: VIEWS.three, current: "q=x" }), 300));
    await openScene(browser, "", "folds", at);
    once(await record(browser, "#under-more", `const s = document.querySelector("#fold-more summary"); s.focus(); s.click();`, 300));
    once(await record(browser, "#under-more", `document.querySelector("#fold-more summary").click();`, 300));
  });
});

// K-1220: the position form's grid gave the condition its gap in one frame, 8 px before it grew and 8 px
// after it folded. A normal first frame of the motion covers that up; a busy machine showed it.
describe.each([1440, 375])("a field that joins a form starts and ends where the form rests, at %i px", (width) => {
  it.each([
    ["the position's condition", "position", "grade", "Support if", "Neutral"],
    ["an expense's place and attendees", "entry", "expenseKind", "Entertainment", "No expense"],
    ["a guest's client folder", "invite", "role", "Client guest", "Editor"],
  ])("%s", async (_what, scene, name, more, less) => {
    await open(scene, { width });
    await run(`for (const d of document.querySelectorAll("#root details")) d.open = true`);
    await browser.until(`document.querySelector('input[name="${name}"]').parentElement.getClientRects().length > 0 && document.getAnimations().length === 0`);
    for (const word of [more, less]) {
      const [before, first, last] = (await stills(browser, "#below", choose(name, word), [0, 219.99])).map((f) => f.y) as [number, number, number];
      await browser.until(`!document.querySelector("#root :is(.k-grow, .k-shrink, .k-grow-x, .k-shrink-x)")`);
      const rest = await browser.evaluate<number>(`document.querySelector("#below").getBoundingClientRect().top + scrollY`);
      const path = `${word}: ${[before, first, last, rest].join(" ")}`;
      expect(Math.abs(first - before), path).toBeLessThan(0.5);
      expect(Math.abs(rest - last), path).toBeLessThan(0.5);
      // On a wide screen the folder opens beside Role, so nothing under them moves.
      if (scene === "invite" && width > 640) expect(rest, path).toBe(before);
      else expect(Math.abs(rest - before), path).toBeGreaterThan(3);
    }
  });
});
