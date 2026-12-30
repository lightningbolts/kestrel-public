// The part of Kestrel's tooltip (K-964, decision 0863) that must run from the first hover: while a
// mouse is on an element with a `title` (or an SVG element with a <title>), the browser would draw
// its own tooltip, so the title is set aside until the mouse leaves. The bubble itself (lib/tips.ts)
// loads later and asks this module what is held.
//
// Everything else that reads a title keeps working:
// - Elements inside a part that draws its own bubble (OWN_TIPS: the seat charts, the Gantt chart,
//   the header's [data-tip] controls) are never touched, so their code still finds `[title]`.
// - While it is set aside, the text stays with assistive technology: as the element's aria-label when
//   the title was its only name, otherwise as a description through aria-describedby. Both are taken
//   away again, exactly, when the title goes back.
// - The text sits in `data-k-title`, which the stylesheet styles as it styles `[title]`.
// - It goes back only as React now has it: from the element's current React props, so a title React
//   removed or changed meanwhile is never restored over its update. A title React sets while the
//   mouse is on the element is taken in turn.

/** Parts that draw their own bubble for their titles, which this tooltip leaves alone. */
export const OWN_TIPS = "[data-seat], .gantt-plot, .gantt-axis, [data-tip]";

const DESC_ID = "k-tip-desc";

export type AsideListener = {
  /** The mouse came to an element whose title is now set aside. */
  enter(el: Element): void;
  /** The mouse left it, and its title is back. */
  leave(el: Element): void;
  /** The held element's title changed while the mouse was on it. */
  change(el: Element): void;
  /** The mouse came to a part that draws its own bubble. */
  own(): void;
};

export type Aside = {
  held(): Element | null;
  pointer(): { x: number; y: number };
  listen(l: AsideListener): () => void;
  uninstall(): void;
};

function svgTitle(el: Element): Element | null {
  for (const c of el.children) if (c.localName === "title") return c;
  return null;
}

/** The element whose title applies at `start`, or null inside a part with its own bubble. */
export function sourceAt(start: EventTarget | null): Element | null {
  if (!(start instanceof Element) || start.closest(OWN_TIPS)) return null;
  for (let el: Element | null = start; el && el !== document.documentElement; el = el.parentElement) {
    if (el.hasAttribute("title") || el.hasAttribute("data-k-title")) return el;
    if (el instanceof SVGElement && svgTitle(el)) return el;
  }
  return null;
}

/** The title text, from the attribute or the SVG <title>, or as set aside while held. */
export function readText(el: Element): string {
  const aside = el.getAttribute("data-k-title");
  if (aside !== null) return aside;
  if (el.hasAttribute("title")) return el.getAttribute("title") ?? "";
  return svgTitle(el)?.textContent ?? "";
}

/**
 * The title React now renders for the element: a string, null when it renders none, or undefined
 * when React does not own the element.
 */
export function reactTitle(el: Element): string | null | undefined {
  const key = Object.keys(el).find((k) => k.startsWith("__reactProps$"));
  if (!key) return undefined;
  const props = (el as unknown as Record<string, Record<string, unknown> | undefined>)[key];
  const t = props?.title;
  return t === undefined || t === null || t === false ? null : String(t);
}

/** Elements and roles whose accessible name comes from their content (accname 1.2, "name from content"). */
const NAMED_BY_CONTENT =
  "a[href], button, summary, th, td, h1, h2, h3, h4, h5, h6, option, legend, caption, " +
  ":is([role=button], [role=link], [role=cell], [role=gridcell], [role=columnheader], [role=rowheader], [role=heading], " +
  "[role=menuitem], [role=option], [role=tab], [role=treeitem], [role=checkbox], [role=radio], [role=switch], [role=tooltip])";

/**
 * Whether the element has a name besides its title, so the title is its description. Otherwise (a
 * span, an abbr, a bare SVG shape) the title is its name.
 */
function hasOwnName(el: Element): boolean {
  if (el.hasAttribute("aria-label") || el.hasAttribute("aria-labelledby")) return true;
  if (!el.matches(NAMED_BY_CONTENT)) return false;
  return (el.textContent ?? "").trim() !== "" || el.querySelector("img[alt]:not([alt=''])") !== null;
}

type Held = {
  el: Element;
  svg: { node: Text; value: string }[] | null;
  /** The aria-label this module set, or null. */
  label: string | null;
  /** The aria-describedby the element had before, when this module added to it; undefined if not. */
  described: string | null | undefined;
};

export function installAside(): Aside {
  let held: Held | null = null;
  let pointer = { x: 0, y: 0 };
  let watch: MutationObserver | null = null;
  const listeners = new Set<AsideListener>();
  let desc: HTMLElement | null = null;

  function describe(text: string): HTMLElement {
    if (!desc) {
      desc = document.createElement("span");
      desc.id = DESC_ID;
      desc.hidden = true;
      document.body.append(desc);
    }
    desc.textContent = text;
    return desc;
  }

  /** Keeps the text with assistive technology while the title is aside. */
  function voice(h: Held, text: string) {
    if (h.label !== null || (h.described === undefined && !hasOwnName(h.el))) {
      h.el.setAttribute("aria-label", text);
      h.label = text;
      return;
    }
    describe(text);
    if (h.described === undefined) {
      h.described = h.el.getAttribute("aria-describedby");
      h.el.setAttribute("aria-describedby", h.described ? `${h.described} ${DESC_ID}` : DESC_ID);
    }
  }

  function unvoice(h: Held) {
    if (h.label !== null && h.el.getAttribute("aria-label") === h.label) h.el.removeAttribute("aria-label");
    if (h.described !== undefined) {
      const now = h.el.getAttribute("aria-describedby");
      const ours = h.described ? `${h.described} ${DESC_ID}` : DESC_ID;
      if (now === ours) {
        if (h.described === null) h.el.removeAttribute("aria-describedby");
        else h.el.setAttribute("aria-describedby", h.described);
      }
    }
  }

  function hold(el: Element) {
    if (el.hasAttribute("title")) {
      const text = el.getAttribute("title") ?? "";
      el.setAttribute("data-k-title", text);
      el.removeAttribute("title");
      const h: Held = { el, svg: null, label: null, described: undefined };
      held = h;
      voice(h, text);
      watch = new MutationObserver(() => {
        if (held !== h || !el.hasAttribute("title")) return;
        const next = el.getAttribute("title") ?? "";
        el.setAttribute("data-k-title", next);
        el.removeAttribute("title");
        voice(h, next);
        for (const l of listeners) l.change(el);
      });
      watch.observe(el, { attributes: true, attributeFilter: ["title"] });
    } else {
      const t = svgTitle(el);
      if (!t) return;
      const text = t.textContent ?? "";
      const nodes = [...t.childNodes].filter((n): n is Text => n.nodeType === Node.TEXT_NODE);
      const h: Held = { el, svg: nodes.map((node) => ({ node, value: node.nodeValue ?? "" })), label: null, described: undefined };
      held = h;
      el.setAttribute("data-k-title", text);
      for (const n of nodes) n.nodeValue = "";
      voice(h, text);
    }
  }

  function release() {
    watch?.disconnect();
    watch = null;
    const h = held;
    held = null;
    if (!h) return;
    const saved = h.el.getAttribute("data-k-title");
    h.el.removeAttribute("data-k-title");
    unvoice(h);
    if (h.svg) {
      // Each text goes back unless React wrote another meanwhile.
      for (const { node, value } of h.svg) if (node.nodeValue === "") node.nodeValue = value;
      return;
    }
    if (h.el.hasAttribute("title")) return;
    // As React has it now; only an element React does not own gets the saved text.
    const now = reactTitle(h.el);
    const value = now === undefined ? saved : now;
    if (value !== null) h.el.setAttribute("title", value);
  }

  const onOver = (e: PointerEvent) => {
    if (e.pointerType !== "mouse") return;
    pointer = { x: e.clientX, y: e.clientY };
    const el = sourceAt(e.target);
    if (el && el === held?.el) return;
    if (held) {
      const left = held.el;
      release();
      for (const l of listeners) l.leave(left);
    }
    if (el) {
      hold(el);
      if (held) for (const l of listeners) l.enter(el);
    } else if (e.target instanceof Element && e.target.closest(OWN_TIPS)) {
      for (const l of listeners) l.own();
    }
  };

  const onOut = (e: PointerEvent) => {
    if (e.pointerType !== "mouse" || !held) return;
    const to = e.relatedTarget;
    if (to instanceof Node && held.el.contains(to)) return;
    // Moving onto another element: its pointerover comes next and swaps the two.
    if (to instanceof Element) return;
    const left = held.el;
    release();
    for (const l of listeners) l.leave(left);
  };

  const opts = { capture: true, passive: true } as const;
  document.addEventListener("pointerover", onOver, opts);
  document.addEventListener("pointerout", onOut, opts);
  return {
    held: () => held?.el ?? null,
    pointer: () => pointer,
    listen(l) {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    uninstall() {
      document.removeEventListener("pointerover", onOver, opts);
      document.removeEventListener("pointerout", onOut, opts);
      release();
      desc?.remove();
      desc = null;
      listeners.clear();
    },
  };
}
