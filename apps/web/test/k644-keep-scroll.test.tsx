// K-644: a view switch keeps the reader's place even when it ends in a full page load (after a
// deploy, Next.js loads the whole page instead of the page data). The test runs the exact script
// text the layout sends (lib/keepScroll.ts) on stand-ins for the window and the document.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { KEEP_SCROLL_FN, KEEP_SCROLL_KEY, KEEP_SCROLL_MS, KEEP_SCROLL_SCRIPT } from "@/lib/keepScroll";
import { Segmented } from "@/components/Segmented";

type Handler = (e: Record<string, unknown>) => void;
type Run = (w: unknown, d: unknown, key: string, ttl: number) => void;
type HistoryCall = (s: unknown, t: string, url?: string | null) => void;
type FakeHistory = { pushState: HistoryCall; replaceState: HistoryCall };
const run = new Function(`return (${KEEP_SCROLL_FN})`)() as Run;

class Target {
  handlers = new Map<string, Handler[]>();
  addEventListener(name: string, fn: Handler) {
    this.handlers.set(name, [...(this.handlers.get(name) ?? []), fn]);
  }
  fire(name: string, e: Record<string, unknown> = {}) {
    for (const fn of this.handlers.get(name) ?? []) fn(e);
  }
}

class FakeWindow extends Target {
  store = new Map<string, string>();
  sessionStorage = {
    getItem: (k: string) => this.store.get(k) ?? null,
    setItem: (k: string, v: string) => void this.store.set(k, v),
    removeItem: (k: string) => void this.store.delete(k),
  };
  scrollY = 0;
  scrolledTo: number[] = [];
  navType = "navigate";
  replacedWith: string[] = [];
  pushed: string[] = [];
  history: FakeHistory = {
    pushState: (_s: unknown, _t: string, url?: string | null) => void this.pushed.push(String(url)),
    replaceState: (_s: unknown, _t: string, url?: string | null) => void this.pushed.push(String(url)),
  };
  location: { href: string; origin: string; pathname: string; search: string; replace: (u: string) => void };
  performance = { getEntriesByType: () => [{ type: this.navType }] };
  URL = URL;
  URLSearchParams = URLSearchParams;
  FormData = class {
    constructor(private form: FakeForm) {}
    forEach(fn: (v: string, k: string) => void) {
      for (const [k, v] of this.form.fields) fn(v, k);
    }
  };
  constructor(href: string) {
    super();
    const u = new URL(href);
    this.location = {
      href: u.href,
      origin: u.origin,
      pathname: u.pathname,
      search: u.search,
      replace: (to: string) => void this.replacedWith.push(to),
    };
  }
  scrollTo(_x: number, y: number) {
    this.scrolledTo.push(y);
    this.scrollY = y;
  }
  setTimeout(fn: () => void) {
    fn();
  }
}

class FakeAnchor {
  tagName = "A";
  target = "";
  constructor(private attrs: Record<string, string>) {}
  closest(sel: string) {
    return sel === "a[href]" ? this : null;
  }
  hasAttribute(a: string) {
    return a in this.attrs;
  }
  getAttribute(a: string) {
    return this.attrs[a] ?? null;
  }
}

class FakeForm {
  tagName = "FORM";
  target = "";
  constructor(
    private attrs: Record<string, string>,
    readonly fields: [string, string][],
  ) {}
  hasAttribute(a: string) {
    return a in this.attrs;
  }
  getAttribute(a: string) {
    return this.attrs[a] ?? null;
  }
}

const PAGE = "https://k.test/w/acme/insights";

/** A page load: runs the script on a new window at `href`, carrying over the tab's storage. */
function load(href: string, from?: FakeWindow, navType = "navigate") {
  const w = new FakeWindow(href);
  if (from) w.store = from.store;
  w.navType = navType;
  const d = new Target();
  run(w, d, KEEP_SCROLL_KEY, KEEP_SCROLL_MS);
  return { w, d };
}

const click = (d: Target, a: FakeAnchor, e: Record<string, unknown> = {}) =>
  d.fire("click", { button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, target: a, ...e });

describe("the keep-scroll script", () => {
  it("parses as the layout sends it", () => {
    expect(() => new Function(KEEP_SCROLL_SCRIPT)).not.toThrow();
  });

  it("brings a full page load of the chosen view back to the reader's place", () => {
    const first = load(PAGE);
    first.w.scrollY = 7454;
    click(first.d, new FakeAnchor({ href: "/w/acme/insights?lean=support", "data-keep-scroll": "" }));
    const next = load(`${PAGE}?lean=support`, first.w);
    expect(next.w.store.has(KEEP_SCROLL_KEY)).toBe(false);
    next.d.fire("DOMContentLoaded");
    expect(next.w.scrolledTo).toEqual([7454]);
    // Once the page has loaded it is put back only if something moved it.
    next.w.fire("load");
    expect(next.w.scrolledTo).toEqual([7454]);
    next.w.scrollY = 7000;
    next.w.fire("load");
    expect(next.w.scrolledTo.at(-1)).toBe(7454);
  });

  it("keeps the place after a reload of the chosen view too", () => {
    const first = load(PAGE);
    first.w.scrollY = 900;
    click(first.d, new FakeAnchor({ href: "?lean=oppose", "data-keep-scroll": "" }));
    const next = load(`${PAGE}?lean=oppose`, first.w, "reload");
    next.d.fire("DOMContentLoaded");
    expect(next.w.scrolledTo).toEqual([900]);
  });

  it("finishes a click lost to a full reload of the page it was made on, then keeps the place", () => {
    const first = load(`${PAGE}?lean=oppose`);
    first.w.scrollY = 7454;
    click(first.d, new FakeAnchor({ href: "/w/acme/insights?lean=support", "data-keep-scroll": "" }));
    // Next.js reloads the page the reader was on.
    const reloaded = load(`${PAGE}?lean=oppose`, first.w, "reload");
    expect(reloaded.w.replacedWith).toEqual(["/w/acme/insights?lean=support"]);
    expect(reloaded.w.store.has(KEEP_SCROLL_KEY)).toBe(true);
    // It sets nothing else up on the page it is leaving.
    expect(reloaded.d.handlers.size).toBe(0);
    const chosen = load(`${PAGE}?lean=support`, reloaded.w);
    chosen.d.fire("DOMContentLoaded");
    expect(chosen.w.scrolledTo).toEqual([7454]);
    expect(chosen.w.store.has(KEEP_SCROLL_KEY)).toBe(false);
  });

  it("drops the record once the client-side navigation reaches the address", () => {
    const { w, d } = load(PAGE);
    w.scrollY = 600;
    click(d, new FakeAnchor({ href: "/w/acme/insights?lean=support", "data-keep-scroll": "" }));
    w.history.replaceState(null, "", "/w/acme/insights?other=1");
    expect(w.store.has(KEEP_SCROLL_KEY)).toBe(true);
    w.history.pushState(null, "", "/w/acme/insights?lean=support");
    expect(w.pushed).toEqual(["/w/acme/insights?other=1", "/w/acme/insights?lean=support"]);
    expect(w.store.has(KEEP_SCROLL_KEY)).toBe(false);
    // A later reload of the page is left alone.
    const later = load(PAGE, w, "reload");
    expect(later.w.replacedWith).toEqual([]);
  });

  it("does nothing once the reader scrolls, taps, or types on the new page", () => {
    for (const input of ["wheel", "touchstart", "keydown", "mousedown"]) {
      const first = load(PAGE);
      first.w.scrollY = 500;
      click(first.d, new FakeAnchor({ href: "/w/acme/insights?lean=support", "data-keep-scroll": "" }));
      const next = load(`${PAGE}?lean=support`, first.w);
      next.w.fire(input);
      next.d.fire("DOMContentLoaded");
      expect(next.w.scrolledTo).toEqual([]);
    }
  });

  it("leaves any other page load at its own place", () => {
    const first = load(PAGE);
    first.w.scrollY = 500;
    click(first.d, new FakeAnchor({ href: "/w/acme/insights?lean=support", "data-keep-scroll": "" }));
    // Another address, Back or Forward, and a record that is too old.
    const other = load(`${PAGE}?lean=oppose`, first.w);
    other.d.fire("DOMContentLoaded");
    expect(other.w.scrolledTo).toEqual([]);
    expect(other.w.store.has(KEEP_SCROLL_KEY)).toBe(false);

    const again = load(PAGE);
    again.w.scrollY = 500;
    click(again.d, new FakeAnchor({ href: "/w/acme/insights?lean=support", "data-keep-scroll": "" }));
    const back = load(`${PAGE}?lean=support`, again.w, "back_forward");
    back.d.fire("DOMContentLoaded");
    expect(back.w.scrolledTo).toEqual([]);

    const old = load(PAGE);
    old.w.store.set(KEEP_SCROLL_KEY, JSON.stringify({ to: "/w/acme/insights?lean=support", y: 500, at: Date.now() - KEEP_SCROLL_MS - 1 }));
    const late = load(`${PAGE}?lean=support`, old.w);
    late.d.fire("DOMContentLoaded");
    expect(late.w.scrolledTo).toEqual([]);
  });

  it("records only plain clicks on marked links on this site", () => {
    const cases: [FakeAnchor, Record<string, unknown>][] = [
      [new FakeAnchor({ href: "/w/acme/insights?lean=support" }), {}],
      [new FakeAnchor({ href: "/w/acme/bills" }), {}],
      [new FakeAnchor({ href: "https://other.test/w/acme/insights", "data-keep-scroll": "" }), {}],
      [new FakeAnchor({ href: "/w/acme/insights?lean=support", "data-keep-scroll": "" }), { metaKey: true }],
      [new FakeAnchor({ href: "/w/acme/insights?lean=support", "data-keep-scroll": "" }), { button: 1 }],
      [new FakeAnchor({ href: "/w/acme/insights?lean=support", "data-keep-scroll": "", download: "" }), {}],
    ];
    for (const [a, e] of cases) {
      const { w, d } = load(PAGE);
      w.scrollY = 300;
      click(d, a, e);
      expect(w.store.has(KEEP_SCROLL_KEY)).toBe(false);
    }
  });

  // K-646: a switch whose options are sibling pages (the district map's Chamber switch) keeps the
  // place too; the mark, not the path, says the control switches the view in place.
  const LOWER = "https://k.test/dashboards/districts/tx-lower";
  const UPPER = "https://k.test/dashboards/districts/tx-upper";
  const senate = () => new FakeAnchor({ href: "/dashboards/districts/tx-upper", "data-keep-scroll": "", "data-toggle": "" });

  it("brings a full load of a sibling page a marked switch opens back to the reader's place", () => {
    const first = load(LOWER);
    first.w.scrollY = 160;
    click(first.d, senate());
    expect(JSON.parse(first.w.store.get(KEEP_SCROLL_KEY)!)).toMatchObject({
      from: "/dashboards/districts/tx-lower",
      to: "/dashboards/districts/tx-upper",
      y: 160,
    });
    const next = load(UPPER, first.w);
    next.d.fire("DOMContentLoaded");
    expect(next.w.scrolledTo).toEqual([160]);
    expect(next.w.store.has(KEEP_SCROLL_KEY)).toBe(false);
  });

  it("finishes a sibling-page click lost to a full reload of the page it was made on", () => {
    const first = load(LOWER);
    first.w.scrollY = 160;
    click(first.d, senate());
    const reloaded = load(LOWER, first.w, "reload");
    expect(reloaded.w.replacedWith).toEqual(["/dashboards/districts/tx-upper"]);
    const chosen = load(UPPER, reloaded.w);
    chosen.d.fire("DOMContentLoaded");
    expect(chosen.w.scrolledTo).toEqual([160]);
  });

  it("never records an unmarked link or a link to another site, whatever its path", () => {
    for (const a of [
      new FakeAnchor({ href: "/dashboards/districts/tx-upper" }),
      new FakeAnchor({ href: "https://other.test/dashboards/districts/tx-upper", "data-keep-scroll": "" }),
    ]) {
      const { w, d } = load(LOWER);
      w.scrollY = 160;
      click(d, a);
      expect(w.store.has(KEEP_SCROLL_KEY)).toBe(false);
      const reloaded = load(LOWER, w, "reload");
      expect(reloaded.w.replacedWith).toEqual([]);
    }
    const { w, d } = load(LOWER);
    d.fire("submit", { target: new FakeForm({ action: "https://other.test/search", "data-keep-scroll": "" }, [["q", "x"]]) });
    expect(w.store.has(KEEP_SCROLL_KEY)).toBe(false);
  });

  it("records a switch made through the router (the map's Bill type menu) as a marked click", () => {
    const first = load(LOWER);
    first.w.scrollY = 420;
    (first.w as unknown as { __kKeepScroll: (h: string) => void }).__kKeepScroll("/dashboards/districts/tx-lower?type=bills");
    const reloaded = load(LOWER, first.w, "reload");
    expect(reloaded.w.replacedWith).toEqual(["/dashboards/districts/tx-lower?type=bills"]);
    const chosen = load(`${LOWER}?type=bills`, reloaded.w);
    chosen.d.fire("DOMContentLoaded");
    expect(chosen.w.scrolledTo).toEqual([420]);
  });

  it("records the address a marked GET menu goes to", () => {
    const { w, d } = load(PAGE);
    w.scrollY = 1200;
    const form = new FakeForm({ action: "/w/acme/insights", "data-keep-scroll": "" }, [
      ["lean", "oppose"],
      ["leg", "wa"],
    ]);
    d.fire("submit", { target: form });
    expect(JSON.parse(w.store.get(KEEP_SCROLL_KEY)!)).toMatchObject({ to: "/w/acme/insights?lean=oppose&leg=wa", y: 1200 });

    const post = load(PAGE);
    post.d.fire("submit", { target: new FakeForm({ method: "post", "data-keep-scroll": "" }, [["a", "b"]]) });
    expect(post.w.store.has(KEEP_SCROLL_KEY)).toBe(false);
  });
});

describe("Segmented", () => {
  const options = [
    { value: "all", label: "All positions", href: "/w/acme/insights" },
    { value: "support", label: "Support", href: "/w/acme/insights?lean=support" },
  ];

  it("marks its links to keep the place, unless the caller asks to scroll", () => {
    const kept = renderToStaticMarkup(<Segmented label="Position" current="all" options={options} />);
    expect(kept.match(/data-keep-scroll=""/g)).toHaveLength(2);
    const scrolls = renderToStaticMarkup(<Segmented label="Position" current="all" options={options} scroll />);
    expect(scrolls).not.toContain("data-keep-scroll");
  });
});
