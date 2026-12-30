// K-1046: the site-wide visual check. One page in headless Chrome is read for the seven kinds of
// fault the owner kept finding, and each fault names its rule, the element and what is wrong. The
// site suite (k1046-site.test.ts) runs it on every page in the list at each width; the fixture suite
// (k1046-check.test.ts) breaks a page on purpose for each rule and asserts that it is reported.
//
//   1. The page scrolls sideways, or a visible element sticks out of the window.
//   2. Visible text is cut with no ellipsis, runs over a neighbour, or breaks inside a word that
//      would fit on its own line.
//   3. A stock control: a native select, date, checkbox, radio or file control in the browser's own
//      look, or a native `title` tooltip (Kestrel draws every title's bubble: decision 0863).
//   4. A legislature menu on a list or feed with no "All legislatures" choice.
//   5. An option list, menu or tab row without the hover glide (lib/glide.ts, SegThumb).
//   6. Ticking, focusing or opening a control moves something it should not.
//   7. A menu or panel that opens with no transition, or a hidden bar whose words still show.
//
// Nothing here sleeps for a fixed time: every wait is for a condition, with a time limit.
import type { Browser } from "./k433-chrome";

export type Fault = { rule: 1 | 2 | 3 | 4 | 5 | 6 | 7; el: string; detail: string };

/** The in-page helpers every script below starts with. */
const HELPERS = `
  const say = (e) => {
    if (!e || !e.tagName) return String(e);
    if (e === document.documentElement || e === document.body) return "page";
    const id = e.id ? "#" + e.id : "";
    const cls = typeof e.className === "string" && e.className.trim() ? "." + e.className.trim().split(/\\s+/).slice(0, 2).join(".") : "";
    const t = (e.getAttribute && (e.getAttribute("aria-label") || "")) || (e.textContent || "").replace(/\\s+/g, " ").trim();
    return e.tagName.toLowerCase() + id + cls + (t ? ' "' + t.slice(0, 48) + '"' : "");
  };
  // One pass reads each element's style once: the walk up for "hidden by an ancestor" is shared.
  const styles = new Map();
  const st = (e) => { let s = styles.get(e); if (!s) { s = getComputedStyle(e); styles.set(e, s); } return s; };
  const hides = new Map();
  const hiddenUp = (a) => {
    if (!a || a === document.documentElement || a === document) return false;
    if (hides.has(a)) return hides.get(a);
    const s = st(a);
    // A closed <details> paints only its summary, though Chrome still lays out the rest (in a slot
    // no element style shows), so its boxes measure as if it were open.
    const folded = a.parentElement?.tagName === "DETAILS" && !a.parentElement.open && a.tagName !== "SUMMARY";
    const v = folded || parseFloat(s.opacity) === 0 || s.display === "none" || s.contentVisibility === "hidden" || a.hasAttribute("inert") ||
      // The visually hidden pattern (.sr-only): a 1 px box that clips its text.
      (s.position === "absolute" && (s.clip === "rect(0px, 0px, 0px, 0px)" || s.clipPath === "inset(50%)")) || hiddenUp(a.parentElement);
    hides.set(a, v);
    return v;
  };
  const shown = (e) => {
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    return st(e).visibility === "visible" && !hiddenUp(e);
  };
  // The nearest ancestor that clips or scrolls its overflow on an axis, or null.
  const clips = new Map();
  const clipper = (e, axis, self = false) => {
    const key = axis + (self ? "s" : "");
    let m = clips.get(e);
    if (m && key in m) return m[key];
    let found = null;
    for (let a = self ? e : e.parentElement; a && a !== document.body && a !== document.documentElement; a = a.parentElement) {
      const s = st(a);
      const o = axis === "x" ? s.overflowX : s.overflowY;
      if (o !== "visible") { found = a; break; }
    }
    if (!m) clips.set(e, (m = {}));
    m[key] = found;
    return found;
  };
  // The part of the window an element's content can show in: its clipping ancestors' boxes, met.
  const boxes = new Map();
  const viewBox = (e) => {
    if (!e || e === document.body || e === document.documentElement) return { l: -1e9, t: -1e9, r: 1e9, b: 1e9 };
    if (boxes.has(e)) return boxes.get(e);
    const up = viewBox(e.parentElement);
    const s = st(e);
    let v = up;
    if (s.overflowX !== "visible" || s.overflowY !== "visible") {
      const r = e.getBoundingClientRect();
      v = { l: s.overflowX !== "visible" ? Math.max(up.l, r.left) : up.l, r: s.overflowX !== "visible" ? Math.min(up.r, r.right) : up.r,
            t: s.overflowY !== "visible" ? Math.max(up.t, r.top) : up.t, b: s.overflowY !== "visible" ? Math.min(up.b, r.bottom) : up.b };
    }
    boxes.set(e, v);
    return v;
  };
  const frames = (n) => new Promise((done) => { const step = (k) => { if (!k) return done(true); let gone = false; const next = () => { if (!gone) { gone = true; step(k - 1); } }; requestAnimationFrame(next); setTimeout(next, 50); }; step(n); });
`;

/** Rules 1, 2, 3 (the stock look) and 7 (a hidden bar's words), at the window's current width. */
export const LAYOUT = `(async () => {
  ${HELPERS}
  await frames(2);
  const out = [];
  const add = (rule, e, detail) => out.push({ rule, el: say(e), detail });
  const W = document.documentElement.clientWidth;
  // Rule 1: sideways scroll, and visible elements past the window's edge outside any scroll box.
  if (document.documentElement.scrollWidth > W + 1) add(1, document.documentElement, "the page scrolls sideways: " + document.documentElement.scrollWidth + " px in a " + W + " px window");
  const all = [...document.body.querySelectorAll("*")].filter((e) => !e.closest("script, style, template, noscript, head"));
  const out1 = new Set();
  for (const e of all) {
    const r = e.getBoundingClientRect();
    if (r.right <= W + 1 && r.left >= -1) continue;
    if (!shown(e)) continue;
    if ([...out1].some((p) => p.contains(e))) continue;
    const box = clipper(e, "x");
    if (box) { const b = box.getBoundingClientRect(); if (b.right <= W + 1 && b.left >= -1) continue; }
    if (getComputedStyle(e).position === "fixed" && (r.right <= 0 || r.left >= W)) continue;
    out1.add(e);
    add(1, e, "sticks out of the " + W + " px window: " + Math.round(r.left) + " to " + Math.round(r.right));
  }
  // Rule 2: text. Each visible text node, its line boxes, and the words in it.
  const texts = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = walker.nextNode())) {
    if (!n.data.trim()) continue;
    const p = n.parentElement;
    if (!p || p.closest("script, style, template, noscript, svg, [aria-hidden='true'] .sel-sizer") || !shown(p)) continue;
    texts.push(n);
  }
  const range = document.createRange();
  const lines = [];
  let words = 0;
  for (const t of texts) {
    const p = t.parentElement, ps = st(p);
    range.selectNodeContents(t);
    const rects = [...range.getClientRects()].filter((x) => x.width > 1 && x.height > 1);
    // Only what shows: a line a clamp or a fold hides runs over nothing.
    const vb = viewBox(p);
    for (const x of rects) {
      const l = Math.max(x.left, vb.l), r = Math.min(x.right, vb.r), tp = Math.max(x.top, vb.t), b = Math.min(x.bottom, vb.b);
      if (r - l > 1 && b - tp > 1) lines.push({ t, p, x: { left: l, right: r, top: tp, bottom: b, width: r - l, height: b - tp } });
    }
    // Cut with no ellipsis: the text runs past an ancestor that clips it (hidden or clip, not a scroll box).
    for (const axis of ["x", "y"]) {
      const c = clipper(p, axis, true);
      if (!c) continue;
      const cs = st(c);
      const o = axis === "x" ? cs.overflowX : cs.overflowY;
      if (o === "auto" || o === "scroll") continue;
      const b = c.getBoundingClientRect();
      const past = rects.some((x) => axis === "x" ? x.right > b.right + 1.5 || x.left < b.left - 1.5 : x.bottom > b.bottom + 1.5 || x.top < b.top - 1.5);
      if (!past) continue;
      let marked = false;
      for (let a = p; a && a !== c.parentElement; a = a.parentElement) {
        const s = st(a);
        if ((axis === "x" && s.textOverflow === "ellipsis") || (s.webkitLineClamp && s.webkitLineClamp !== "none")) { marked = true; break; }
      }
      // A box clipped to nothing (a fold or a collapsed row) hides its text whole; that is not a cut.
      if (!marked && b.width > 2 && b.height > 2) add(2, p, "text is cut with no ellipsis (" + (axis === "x" ? "sideways" : "below") + ") by " + say(c).slice(0, 60));
    }
    // A word broken across lines that would fit on a line of its own. A word may break at its own
    // hyphen, dash or slash; a word wider than its box may break as a last resort.
    // Only a text that takes more than one line can break a word.
    if (words > 6000 || ps.whiteSpace.startsWith("pre") || new Set(rects.map((x) => Math.round(x.top))).size < 2) continue;
    const re = /[^\\s\\-\\u2013\\u2014/]+[-\\u2013\\u2014/]?/g;
    let m;
    while ((m = re.exec(t.data)) && words <= 6000) {
      if (m[0].length < 3) continue;
      words++;
      range.setStart(t, m.index);
      range.setEnd(t, m.index + m[0].length);
      const wr = [...range.getClientRects()].filter((x) => x.width > 0.5);
      if (new Set(wr.map((x) => Math.round(x.top))).size < 2) continue;
      const width = wr.reduce((s, x) => s + x.width, 0);
      let block = p;
      while (block && getComputedStyle(block).display.startsWith("inline")) block = block.parentElement;
      const bs = getComputedStyle(block);
      const room = block.clientWidth - parseFloat(bs.paddingLeft) - parseFloat(bs.paddingRight);
      if (width <= room - 0.5) add(2, p, 'breaks inside "' + m[0] + '", which fits its ' + Math.round(room) + " px line");
    }
  }
  range.detach();
  // Text that runs over other text: line boxes of two text nodes that overlap.
  lines.sort((a, b) => a.x.top - b.x.top);
  const seen = new Set();
  for (let i = 0; i < lines.length; i++) {
    const a = lines[i];
    for (let j = i + 1; j < lines.length && lines[j].x.top < a.x.bottom; j++) {
      const b = lines[j];
      if (a.t === b.t) continue;
      const w = Math.min(a.x.right, b.x.right) - Math.max(a.x.left, b.x.left);
      const h = Math.min(a.x.bottom, b.x.bottom) - Math.max(a.x.top, b.x.top);
      if (w <= 2 || h <= Math.min(a.x.height, b.x.height) * 0.3) continue;
      const key = say(a.p) + "|" + say(b.p);
      if (seen.has(key) || seen.size > 300) continue;
      seen.add(key);
      // Both texts must be painted there: hit-test the overlap's middle, scrolled into the window.
      const cx = (Math.max(a.x.left, b.x.left) + Math.min(a.x.right, b.x.right)) / 2;
      const cy = (Math.max(a.x.top, b.x.top) + Math.min(a.x.bottom, b.x.bottom)) / 2;
      const y0 = scrollY;
      scrollTo(scrollX, Math.max(0, y0 + cy - innerHeight / 2));
      const hits = document.elementsFromPoint(cx, cy - (scrollY - y0));
      scrollTo(scrollX, y0);
      const painted = (e) => hits.some((h) => h === e || e.contains(h));
      if (!painted(a.p) || !painted(b.p)) continue;
      add(2, a.p, "text runs over " + say(b.p).slice(0, 60));
    }
  }
  // Rule 3: a control in the browser's own look.
  for (const e of document.querySelectorAll("select, input[type=checkbox], input[type=radio], input[type=date], input[type=datetime-local], input[type=month], input[type=week], input[type=time], input[type=file], input[type=range], progress, meter")) {
    if (!shown(e)) continue;
    const cs = getComputedStyle(e);
    // A native select opens the browser's own list, whatever its button looks like.
    if (e.tagName === "SELECT") { add(3, e, "a native select"); continue; }
    if (e.type === "file") {
      const f = getComputedStyle(e, "::file-selector-button");
      if (f.borderRadius === "0px" || f.backgroundColor === "rgb(239, 239, 239)" || f.backgroundColor === "rgba(239, 239, 239, 0.3)") add(3, e, "a file control in the browser's own look");
      continue;
    }
    if (/^(date|datetime-local|month|week|time)$/.test(e.type)) {
      // The browser's own parts a reader sees are its calendar button (which opens its own calendar)
      // and the square stock box; DatePick hides the first once scripts run and draws its own.
      // Chrome draws its calendar button at the field's right end, so whatever is hit there is what
      // the reader sees: the field itself means the browser's button.
      const fr = e.getBoundingClientRect(), y0 = scrollY;
      scrollTo(scrollX, Math.max(0, y0 + fr.top - innerHeight / 2));
      const fr2 = e.getBoundingClientRect();
      const there = document.elementFromPoint(fr2.right - 14, fr2.top + fr2.height / 2);
      scrollTo(scrollX, y0);
      const own = there === e;
      if (cs.borderRadius === "0px" || own) add(3, e, "a " + e.type + " field in the browser's own look (" + (own ? "its own calendar button" : "a square stock box") + ")");
      continue;
    }
    if (cs.appearance !== "none") add(3, e, "a native " + (e.type || e.tagName.toLowerCase()) + " in the browser's own look (appearance: " + cs.appearance + ")");
  }
  for (const e of document.querySelectorAll("datalist")) if (e.id && document.querySelector('[list="' + e.id + '"]')) add(3, e, "a native datalist");
  // Rule 7: a hidden bar whose words still show (visibility: visible under a hidden ancestor).
  for (const e of all) {
    const cs = st(e);
    if (cs.visibility !== "hidden") continue;
    if (e.parentElement && st(e.parentElement).visibility === "hidden") continue;
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const leak = [...e.querySelectorAll("*")].find((k) => st(k).visibility === "visible" && k.textContent.trim() && k.getBoundingClientRect().width > 1);
    if (leak) add(7, leak, "shows inside a hidden " + say(e).slice(0, 60));
  }
  return out;
})()`;

/** The boxes of the page's elements in normal flow, by place in the document, for rule 6. */
const BOXES = `(() => {
  const out = {};
  const els = [...document.body.querySelectorAll("h1, h2, h3, p, li, tr, td, th, a, button, input, label, select, textarea, img, section, header, footer, nav, main, aside, form, table, summary")];
  // Whether an element or an ancestor is out of the flow or rides the scroll (fixed, absolute or
  // sticky), each answered once.
  const loose = new Map();
  const out1 = (a) => { if (!a || a === document.documentElement) return false; if (loose.has(a)) return loose.get(a); const p = getComputedStyle(a).position; const v = p === "fixed" || p === "absolute" || p === "sticky" || out1(a.parentElement); loose.set(a, v); return v; };
  // What a scroll box has scrolled, summed up the ancestors: a box scrolling to show the focus moves
  // its content on the screen but not in the page.
  const scrolled = new Map();
  const within = (a) => { if (!a || a === document.body || a === document.documentElement) return [0, 0]; if (scrolled.has(a)) return scrolled.get(a);
    const up = within(a.parentElement); const v = [up[0] + a.scrollLeft, up[1] + a.scrollTop]; scrolled.set(a, v); return v; };
  // Each element keeps one number for the page's life, so an element a menu adds never takes the
  // place of another in the comparison.
  window.__k1046n = window.__k1046n || 0;
  els.forEach((e, i) => {
    if (i > 2500) return;
    if (!e.__k1046id) e.__k1046id = ++window.__k1046n;
    const r = e.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return;
    // The browser's own answer: hidden, in a closed <details>, or under content-visibility is unseen.
    if (!e.checkVisibility({ visibilityProperty: true, contentVisibilityAuto: true }) || out1(e)) return;
    const [sx, sy] = within(e.parentElement);
    out[e.__k1046id] = [Math.round((r.left + scrollX + sx) * 2) / 2, Math.round((r.top + scrollY + sy) * 2) / 2, Math.round(r.width * 2) / 2, Math.round(r.height * 2) / 2, e.tagName.toLowerCase() + (e.id ? "#" + e.id : "") + " " + (e.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 40)];
  });
  out.__at = [scrollX, scrollY, document.scrollingElement ? document.scrollingElement.tagName : "", innerHeight];
  return out;
})()`;
type Boxes = Record<string, [number, number, number, number, string]>;

function moved(before: Boxes, after: Boxes, skip: (label: string) => boolean = () => false): string[] {
  const out: string[] = [];
  for (const [k, b] of Object.entries(before)) {
    if (k === "__at") continue;
    const a = after[k];
    if (!a || a[4] !== b[4] || skip(b[4])) continue;
    const d = Math.max(Math.abs(a[0] - b[0]), Math.abs(a[1] - b[1]), Math.abs(a[2] - b[2]), Math.abs(a[3] - b[3]));
    if (d > 0.5) out.push(`${b[4]} (${d} px${out.length ? "" : `: ${b.slice(0, 4).join(",")} to ${a.slice(0, 4).join(",")}, page at ${JSON.stringify(before.__at)} then ${JSON.stringify(after.__at)}`})`);
  }
  return out;
}

const settle = `(async () => {
  const frames = (n) => new Promise((done) => { const step = (k) => { if (!k) return done(true); let gone = false; const next = () => { if (!gone) { gone = true; step(k - 1); } }; requestAnimationFrame(next); setTimeout(next, 50); }; step(n); });
  await frames(1);
  // A motion that ends within 400 ms (a menu's drop, a fade, a glide) plays out; a looping one
  // (a spinner, a shimmer) is not waited for.
  const running = document.getAnimations().filter((a) => {
    if (a.playState !== "running") return false;
    const end = a.effect?.getComputedTiming?.().endTime ?? Infinity;
    return Number.isFinite(end) && end - (Number(a.currentTime) || 0) <= 400;
  });
  // The page's own requests answer first (a panel that rewords itself when its lookup lands).
  for (const until = Date.now() + 3000; (window.__k1046busy || 0) > 0 && Date.now() < until; ) await new Promise((r) => setTimeout(r, 20));
  if (running.length) await Promise.race([Promise.all(running.map((a) => a.finished.catch(() => null))), new Promise((r) => setTimeout(r, 450))]);
  await frames(1);
  return true;
})()`;

/** Every finite motion on the page (an intro that types or draws for seconds) plays out first, so a
 *  later comparison sees only what the reader's own action moved. Looping motions are not waited for. */
const STILL = `(async () => {
  const finite = document.getAnimations().filter((a) => a.playState === "running" && Number.isFinite(a.effect?.getComputedTiming?.().endTime ?? Infinity));
  window.__k1046still = finite.map((a) => (a.animationName || a.transitionProperty || "js") + ":" + Math.round(a.effect.getComputedTiming().endTime - (a.currentTime || 0))).join(" ");
  if (finite.length) await Promise.race([Promise.all(finite.map((a) => a.finished.catch(() => null))), new Promise((r) => setTimeout(r, 5000))]);
  return true;
})()`;

/** The page's boxes once it holds still: two snapshots a settle apart agree (a panel that rewords
 *  itself when it comes into view has had its say), at most four tries. */
async function steady(page: Browser): Promise<Boxes> {
  let a = await page.evaluate<Boxes>(BOXES);
  for (let k = 0; k < 4; k++) {
    await page.evaluate(settle);
    const b = await page.evaluate<Boxes>(BOXES);
    if (!moved(a, b).length) return b;
    a = b;
  }
  return a;
}

async function at(page: Browser, selector: string, index: number): Promise<{ x: number; y: number } | null> {
  return page.evaluate<{ x: number; y: number } | null>(`(() => {
    const e = document.querySelectorAll(${JSON.stringify(selector)})[${index}];
    if (!e) return null;
    e.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return null;
    return { x: Math.round(r.left + Math.min(r.width / 2, 12)), y: Math.round(r.top + r.height / 2) };
  })()`);
}

const KEY: Record<string, number> = { Tab: 9, Escape: 27 };
/** A key press with no fixed wait after it (the helper's key() sleeps 100 ms). */
async function press(page: Browser, key: "Tab" | "Escape"): Promise<void> {
  const base = { key, code: key, windowsVirtualKeyCode: KEY[key], modifiers: 0 };
  await page.send("Input.dispatchKeyEvent", { type: "rawKeyDown", ...base });
  await page.send("Input.dispatchKeyEvent", { type: "keyUp", ...base });
}

async function hover(page: Browser, x: number, y: number): Promise<void> {
  await page.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, pointerType: "mouse" });
}
async function click(page: Browser, x: number, y: number): Promise<void> {
  await hover(page, x, y);
  for (const type of ["mousePressed", "mouseReleased"]) await page.send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1, pointerType: "mouse" });
}

/** The visible elements a selector names, as indexes into querySelectorAll, at most `most`. */
async function visibleIndexes(page: Browser, selector: string, most: number): Promise<number[]> {
  return page.evaluate<number[]>(`(() => { ${HELPERS} return [...document.querySelectorAll(${JSON.stringify(selector)})].map((e, i) => [e, i]).filter(([e]) => shown(e)).slice(0, ${most}).map(([, i]) => i); })()`);
}

const POPUP = `[role="listbox"], [role="menu"], [role="dialog"]:not(dialog:not([open]))`;

/**
 * Rules 3 (a native title tooltip), 5, 6 and 7 by doing what a reader does: hover titled elements,
 * open each menu, hover its options, tick boxes, and tab through the controls. The page must be
 * freshly loaded at the width to check; it is left with every menu closed and every box as it was.
 */
export async function interact(page: Browser, opts: { menus?: number; boxes?: number; titles?: number; tabs?: number; step?: (s: string) => void } = {}): Promise<Fault[]> {
  const out: Fault[] = [];
  let mark = Date.now();
  const lap = (name: string) => { opts.step?.(`  ${name} ${Date.now() - mark}`); mark = Date.now(); };
  const { menus = 3, boxes = 3, titles = 5, tabs = 4 } = opts;
  await page.evaluate(STILL);
  await page.evaluate(`scrollTo(0, 0), document.activeElement?.blur?.(), true`);
  lap("still");
  // Rule 3: Kestrel sets a title aside while the mouse rests on it, so the browser draws nothing.
  for (const i of await visibleIndexes(page, "[title]:not(iframe):not(link):not(style)", titles)) {
    const p = await at(page, "[title]:not(iframe):not(link):not(style)", i);
    if (!p) continue;
    await hover(page, p.x, p.y);
    // The title is set aside in the mouse event's own handler, which has run when the event returns.
    const left = await page.evaluate<string | null>(`(async () => {
      const e = document.querySelectorAll("[title]:not(iframe):not(link):not(style)")[${i}];
      const under = document.elementFromPoint(${p.x}, ${p.y});
      if (!e || !under || !(e === under || e.contains(under))) return null;
      return e.hasAttribute("title") && e.getAttribute("title") ? (e.tagName.toLowerCase() + ' "' + e.getAttribute("title").slice(0, 48) + '"') : null;
    })()`);
    if (left) out.push({ rule: 3, el: left, detail: "a native title tooltip: the title stays on the element under the mouse" });
  }
  await hover(page, 0, 0);
  lap("titles");
  // Rules 5, 6 and 7 for each menu button: it opens on a transition, its options glide, and opening
  // it moves nothing in the page.
  const MENU = `button[aria-haspopup="listbox"], button[aria-haspopup="menu"], button[aria-haspopup="true"], [role="combobox"][aria-haspopup="listbox"]:not(input), details:not([open]):has(> [role="menu"]) > summary`;
  for (const i of await visibleIndexes(page, MENU, menus)) {
    const p = await at(page, MENU, i);
    if (!p) continue;
    const before = await steady(page);
    const label = await page.evaluate<string>(`(() => { ${HELPERS}
      // The popups already showing are not this menu's.
      window.__k1046pre = new Set([...document.querySelectorAll(${JSON.stringify(POPUP)})].filter((e) => shown(e)));
      window.__k1046btn = document.querySelectorAll(${JSON.stringify(MENU)})[${i}];
      return say(window.__k1046btn); })()`);
    await click(page, p.x, p.y);
    const FIND = `(() => { ${HELPERS}
      const b = window.__k1046btn, own = b.getAttribute("aria-controls") && document.getElementById(b.getAttribute("aria-controls"));
      if (own && shown(own)) return own;
      return [...document.querySelectorAll(${JSON.stringify(POPUP)})].find((e) => !window.__k1046pre.has(e) && shown(e)) || null; })()`;
    const open = await page.until(`!!${FIND}`, 1500).then(() => true, () => false);
    if (!open) continue;
    const motion = await page.evaluate<{ anim: boolean; item: { x: number; y: number } | null; host: string }>(`(() => {
      const pop = ${FIND};
      const moving = (e) => { const s = getComputedStyle(e); return (s.animationName !== "none" && parseFloat(s.animationDuration) > 0) || (s.transitionProperty !== "none" && s.transitionDuration.split(",").some((d) => parseFloat(d) > 0) && /opacity|transform|translate|scale|all/.test(s.transitionProperty)); };
      let anim = false;
      for (let a = pop, k = 0; a && k < 3; a = a.parentElement, k++) if (moving(a)) anim = true;
      if (pop.getAnimations({ subtree: true }).length) anim = true;
      const items = [...pop.querySelectorAll('[role="option"], [role="menuitem"], [role="menuitemradio"], [role="menuitemcheckbox"], li, a, button')].filter((e) => e.getBoundingClientRect().height > 4);
      const it = items[1] || items[0];
      const r = it ? it.getBoundingClientRect() : null;
      return { anim, item: r ? { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) } : null, host: pop.tagName.toLowerCase() + (pop.className ? "." + String(pop.className).split(" ")[0] : "") };
    })()`);
    if (!motion.anim) out.push({ rule: 7, el: label, detail: `its ${motion.host} opens with no transition` });
    // Rule 1 for what opens: a menu stays inside the window.
    const past = await page.evaluate<string | null>(`(() => { const pop = ${FIND}; if (!pop) return null; const r = pop.getBoundingClientRect(), W = document.documentElement.clientWidth;
      return r.left < -0.5 || r.right > W + 0.5 ? Math.round(r.left) + " to " + Math.round(r.right) + " in a " + W + " px window" : null; })()`);
    if (past) out.push({ rule: 1, el: label, detail: `its ${motion.host} opens past the window: ${past}` });
    if (motion.item) {
      await hover(page, motion.item.x, motion.item.y);
      const glides = await page.evaluate<boolean>(`(async () => {
        await new Promise((r) => { requestAnimationFrame(r); setTimeout(r, 50); });
        const pop = ${FIND};
        if (!pop) return true;
        return !!(pop.closest('[data-glide="on"]') || pop.querySelector('[data-glide="on"]'));
      })()`);
      if (!glides) out.push({ rule: 5, el: label, detail: `its options have no hover glide` });
    }
    await page.evaluate(settle);
    const after = await page.evaluate<Boxes>(BOXES);
    const shift = moved(before, after);
    if (shift.length) out.push({ rule: 6, el: label, detail: `opening it moves ${shift.slice(0, 3).join("; ")}` });
    await press(page, "Escape");
    await page.until(`![...document.querySelectorAll(${JSON.stringify(POPUP)})].some((e) => e.getBoundingClientRect().height > 4 && getComputedStyle(e).visibility === "visible" && !e.closest("dialog[open]"))`, 1500).catch(() => undefined);
    await hover(page, 0, 0);
  }
  lap("menus");
  // Rule 7: a form that opens in place (a <details> holding fields) opens on a transition.
  const FORM = `details:not([open]):has(input:not([type="hidden"]), textarea, button[type="submit"]) > summary`;
  for (const i of await visibleIndexes(page, FORM, 3)) {
    const p = await at(page, FORM, i);
    if (!p) continue;
    const label = await page.evaluate<string>(`(() => { ${HELPERS} return say(document.querySelectorAll(${JSON.stringify(FORM)})[${i}]); })()`);
    await page.evaluate(`window.__k1046 = document.querySelectorAll(${JSON.stringify(FORM)})[${i}].parentElement, true`);
    await click(page, p.x, p.y);
    const open = await page.until(`window.__k1046.open`, 1500).then(() => true, () => false);
    if (!open) continue;
    const anim = await page.evaluate<boolean>(`(() => {
      const d = window.__k1046;
      const moving = (e) => { const s = getComputedStyle(e); return (s.animationName !== "none" && parseFloat(s.animationDuration) > 0) || e.getAnimations().length > 0; };
      return moving(d) || [...d.children].some((k) => k.tagName !== "SUMMARY" && moving(k)) || getComputedStyle(d, "::details-content").transitionDuration.split(",").some((x) => parseFloat(x) > 0);
    })()`);
    if (!anim) out.push({ rule: 7, el: label, detail: "the form opens with no transition" });
    await page.evaluate(`(window.__k1046.open = false, true)`);
    await page.evaluate(settle);
  }
  lap("forms");
  // Rule 5: a tab row or segmented control glides under the pointer, or slides its thumb.
  const ROW = `[role="tablist"], .seg`;
  for (const i of await visibleIndexes(page, ROW, 3)) {
    const spot = await page.evaluate<{ x: number; y: number; label: string } | null>(`(() => { ${HELPERS}
      const row = document.querySelectorAll(${JSON.stringify(ROW)})[${i}];
      if (row.children.length < 2) return null;
      if (row.querySelector(":scope > .seg-thumb")) return null;
      row.scrollIntoView({ block: "center", behavior: "instant" });
      const item = [...row.children].filter((k) => k.getBoundingClientRect().width > 2)[1];
      if (!item) return null;
      const r = item.getBoundingClientRect();
      return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2), label: say(row) }; })()`);
    if (!spot) continue;
    await hover(page, spot.x, spot.y);
    const glides = await page.evaluate<boolean>(`(async () => {
      await new Promise((r) => { requestAnimationFrame(r); setTimeout(r, 50); });
      const row = document.querySelectorAll(${JSON.stringify(ROW)})[${i}];
      return !!(row.closest('[data-glide="on"]') || row.querySelector('[data-glide="on"]'));
    })()`);
    if (!glides) out.push({ rule: 5, el: spot.label, detail: "a tab row with no glide or thumb" });
    await hover(page, 0, 0);
  }
  lap("rows");
  // Rule 6: ticking a box moves nothing (the box itself included).
  const BOX = `input[type="checkbox"]:not([disabled]), input[type="radio"]:not([disabled])`;
  for (const i of await visibleIndexes(page, BOX, boxes)) {
    const p = await page.evaluate<{ x: number; y: number } | null>(`(() => {
      const e = document.querySelectorAll(${JSON.stringify(BOX)})[${i}];
      if (e.form && e.form.getAttribute("method") === "get" && e.form.querySelector('[type="submit"]') === null && e.closest("[data-autosubmit], .list-filters, .filter-fields")) return null;
      e.scrollIntoView({ block: "center", behavior: "instant" });
      const r = e.getBoundingClientRect();
      return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) };
    })()`);
    if (!p) continue;
    const url = await page.evaluate<string>("location.href");
    const before = await steady(page);
    const label = await page.evaluate<string>(`(() => { ${HELPERS} const e = document.querySelectorAll(${JSON.stringify(BOX)})[${i}]; return say(e.closest("label") || e); })()`);
    await click(page, p.x, p.y);
    await page.evaluate(settle);
    // A box that loads another page (a filter) is not a tick in place.
    if ((await page.evaluate<string>("location.href")) !== url) break;
    const after = await page.evaluate<Boxes>(BOXES);
    const shift = moved(before, after);
    if (shift.length) out.push({ rule: 6, el: label, detail: `ticking it moves ${shift.slice(0, 3).join("; ")}` });
    await click(page, p.x, p.y);
    await page.evaluate(settle);
  }
  lap("boxes");
  // Rule 6: moving the focus through the page's controls moves nothing.
  if (tabs > 0) {
    await page.evaluate(`(document.activeElement && document.activeElement.blur && document.activeElement.blur(), scrollTo(0, 0), true)`);
    await page.evaluate(settle);
    const url = await page.evaluate<string>("location.href");
    let before = await steady(page);
    for (let k = 0; k < tabs; k++) {
      await press(page, "Tab");
      await page.evaluate(settle);
      if ((await page.evaluate<string>("location.href")) !== url) break;
      const after = await page.evaluate<Boxes>(BOXES);
      const shift = moved(before, after);
      if (shift.length) {
        const label = await page.evaluate<string>(`(() => { ${HELPERS} return say(document.activeElement); })()`);
        out.push({ rule: 6, el: label, detail: `focusing it moves ${shift.slice(0, 3).join("; ")}` });
      }
      before = after;
    }
  }
  lap("tabs");
  return out;
}

/**
 * Rule 4: every legislature menu on the page offers "All legislatures". A legislature menu is a menu
 * labelled Legislature (or named state) whose options are legislatures.
 */
export async function legislatureMenus(page: Browser): Promise<Fault[]> {
  const SEL = `button[aria-haspopup="listbox"]`;
  const found = await page.evaluate<{ i: number; label: string }[]>(`(() => { ${HELPERS}
    return [...document.querySelectorAll(${JSON.stringify(SEL)})].map((e, i) => ({ e, i })).filter(({ e }) => {
      const name = (e.getAttribute("aria-label") || "") + " " + (e.closest(".sel")?.querySelector("input[type=hidden]")?.name || "") + " " + (document.querySelector('label[for="' + e.id + '"]')?.textContent || "") + " " + (e.closest(".field, label")?.textContent || "");
      return shown(e) && /legislature|jurisdiction|\\bstate\\b/i.test(name);
    }).map(({ e, i }) => ({ i, label: say(e) })); })()`);
  const out: Fault[] = [];
  for (const { i, label } of found) {
    const p = await at(page, SEL, i);
    if (!p) continue;
    await click(page, p.x, p.y);
    const open = await page.until(`!!document.querySelector('[role="listbox"]')`, 1500).then(() => true, () => false);
    if (!open) continue;
    const options = await page.evaluate<string[]>(`[...document.querySelectorAll('[role="listbox"] [role="option"]')].map((o) => o.textContent.trim())`);
    // Only a menu of legislatures: at least two of its options name one.
    const legislatures = options.filter((o) => /legislature|congress|assembly|washington|oregon|california|texas|new york|florida|ohio|michigan|all /i.test(o));
    if (legislatures.length >= 2 && !options.includes("All legislatures")) out.push({ rule: 4, el: label, detail: `a legislature menu with no "All legislatures" choice (first: ${options.slice(0, 3).join(", ")})` });
    await press(page, "Escape");
    await page.until(`!document.querySelector('[role="listbox"]') || document.querySelector('[role="listbox"]').getBoundingClientRect().height < 4`, 1500).catch(() => undefined);
  }
  return out;
}

/** Counts the page's requests in flight (window.__k1046busy), installed before any page script, so a
 *  comparison can wait for the page's own lookups to answer. Call once per window. */
export async function track(page: Browser): Promise<void> {
  await page.send("Page.addScriptToEvaluateOnNewDocument", {
    source: `(() => { const f = window.fetch; window.__k1046busy = 0; window.fetch = function (...a) { window.__k1046busy++; return f.apply(this, a).finally(() => { window.__k1046busy--; }); }; })();`,
  });
}

/** Waits for a page to be ready to measure: loaded, fonts in, hydrated, no request in flight. */
export async function ready(page: Browser, ms = 20_000): Promise<void> {
  await page.until(`document.readyState === "complete"`, ms);
  await page.evaluate(`Promise.race([document.fonts.ready.then(() => true), new Promise((r) => setTimeout(() => r(false), 5000))])`);
  await page.until(`!document.getElementById("__next-build-watcher") && (Object.keys(document).some((k) => k.startsWith("__reactContainer")) || Object.keys(document.documentElement).some((k) => k.startsWith("__reactFiber")) || !document.querySelector("script[src*='_next']"))`, ms);
  await page.evaluate(settle);
}

/** Sets the window's width without loading the page again, and waits for the new layout. */
export async function resize(page: Browser, width: number, theme: "light" | "dark" = "light"): Promise<void> {
  await page.send("Emulation.setDeviceMetricsOverride", { width, height: 812, deviceScaleFactor: 1, mobile: false });
  await page.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: theme }] });
  await page.evaluate(settle);
}
