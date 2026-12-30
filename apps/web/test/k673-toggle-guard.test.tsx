// K-673 (decision 0672), building on K-645 (decision 0657): a view switch clicked before the page
// hydrates never reloads or scrolls. The <head> guard (lib/toggleGuard.ts) holds a plain click on a
// view-switch link until React has hydrated that very link, then clicks it again so its own handler
// (the router, without scrolling) takes it. The root hydrating is not enough: a page's content
// hydrates later, in its Suspense boundary.
//
// The guard test runs the exact script text the layout sends on stand-ins for the window and the
// document (no DOM library in the repo; test/k673-prehydration-browser.test.ts runs it in Chrome
// with the real React). The stand-in dispatches a click as the browser does: the document's capture
// listeners (the guard first), then React's root listener (a hydrated element's own onClick), then
// the window's bubble listeners, then the default action (a page load) if nothing prevented it.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it, vi } from "vitest";
import {
  HOLD_NAV_ATTR,
  HYDRATED_ATTR,
  TOGGLE_ATTR,
  TOGGLE_GUARD_FN,
  TOGGLE_GUARD_MS,
  TOGGLE_GUARD_SCRIPT,
  TOGGLE_HOLD_MS,
  TOGGLE_MISSES,
  TOGGLE_POLL_MS,
  TOGGLE_RETRY_MS,
  TOGGLE_SENDS,
  TOGGLE_STALL_MS,
  VIEW_SWITCH_SELECTOR,
  type ToggleGuardApi,
} from "@/lib/toggleGuard";

type Run = (w: unknown, d: unknown, ttl: number) => void;
const run = new Function(`return (${TOGGLE_GUARD_FN})`)() as Run;
const ORIGIN = "https://kestrel.test";

class FakeEvent {
  prevented = false;
  stopped = false;
  button = 0;
  metaKey = false;
  ctrlKey = false;
  shiftKey = false;
  altKey = false;
  target: unknown = null;
  submitter: unknown = null;
  constructor(fields: Record<string, unknown>) {
    Object.assign(this, fields);
  }
  get defaultPrevented() {
    return this.prevented;
  }
  preventDefault() {
    this.prevented = true;
  }
  stopImmediatePropagation() {
    this.stopped = true;
  }
}

/** One simple selector: tag, .class, [attr], in any combination; a comma list matches any. */
function matches(el: FakeElement, selector: string): boolean {
  return selector.split(",").some((one) => {
    const m = /^([a-z]+)?(?:\.([\w-]+))?(?:\[([\w-]+)\])?$/i.exec(one.trim());
    if (!m) throw new Error(`selector not supported by the stand-in: ${one}`);
    const [, tag, cls, attr] = m;
    if (tag && el.tagName !== tag.toUpperCase()) return false;
    if (cls && !(el.getAttribute("class") ?? "").split(/\s+/).includes(cls)) return false;
    if (attr && !el.hasAttribute(attr)) return false;
    return true;
  });
}

class FakeElement {
  attrs: Record<string, string>;
  target = "";
  isConnected = true;
  parent: FakeElement | null = null;
  children: FakeElement[] = [];
  /** What React's handler does with a plain click, once React has hydrated this element. */
  onClick: ((e: FakeEvent) => void) | null = null;
  constructor(
    readonly tagName: string,
    attrs: Record<string, string> = {},
  ) {
    this.attrs = { ...attrs };
  }
  hasAttribute(a: string) {
    return a in this.attrs;
  }
  getAttribute(a: string) {
    return this.attrs[a] ?? null;
  }
  setAttribute(a: string, v: string) {
    this.attrs[a] = v;
  }
  removeAttribute(a: string) {
    delete this.attrs[a];
  }
  append(...kids: FakeElement[]) {
    for (const k of kids) {
      k.parent = this;
      this.children.push(k);
    }
    return this;
  }
  closest(sel: string): FakeElement | null {
    if (matches(this, sel)) return this;
    return this.parent ? this.parent.closest(sel) : null;
  }
  querySelectorAll(sel: string): FakeElement[] {
    const out: FakeElement[] = [];
    const walk = (el: FakeElement) =>
      el.children.forEach((k) => {
        if (matches(k, sel)) out.push(k);
        walk(k);
      });
    walk(this);
    return out;
  }
  /** React hydrates this element: it gets React's props, as react-dom puts them on a DOM node. */
  hydrate(onClick: ((e: FakeEvent) => void) | null) {
    (this as unknown as Record<string, unknown>)["__reactProps$k673"] = {};
    this.onClick = onClick;
  }
}

/** A page: the guard script runs on a stand-in window and document, with a clock. */
function page() {
  const capture = new Map<string, ((e: FakeEvent) => void)[]>();
  const bubble = new Map<string, ((e: FakeEvent) => void)[]>();
  let timers: { fn: () => void; at: number; id: number }[] = [];
  let now = 0;
  let nextId = 1;
  const root = new FakeElement("HTML");
  const vars = new Map<string, string>();
  (root as unknown as { style: unknown }).style = {
    getPropertyValue: (k: string) => vars.get(k) ?? "",
    setProperty: (k: string, v: string) => vars.set(k, v),
    removeProperty: (k: string) => vars.delete(k),
  };
  const loads: string[] = [];
  const kept: string[] = [];
  /** Every request the page made through window.fetch, as the browser got it. */
  const fetched: string[] = [];
  /** The callbacks on each request's promise still waiting for its response, in order. */
  const waiting: [(v: unknown) => void, (e: unknown) => void][][] = [];
  /** Where the window was scrolled to by script, in order. */
  const scrolls: number[] = [];
  /** The page's own height; the room the guard adds (--pager-hold) sits under it. */
  const height = { value: 20000 };
  const room = () => parseFloat(vars.get("--pager-hold") ?? "0") || 0;
  const d = {
    documentElement: root,
    scrollingElement: {
      get scrollHeight() {
        return height.value + room();
      },
    },
    addEventListener(name: string, fn: (e: FakeEvent) => void, useCapture?: boolean) {
      if (!useCapture) throw new Error("the guard listens on the document in the capture phase");
      capture.set(name, [...(capture.get(name) ?? []), fn]);
    },
  };
  const w: Record<string, unknown> & { scrollY: number; innerHeight: number } = {
    URL,
    URLSearchParams,
    /** FormData over a stand-in form's `fields`. */
    FormData: class {
      constructor(readonly f: { fields?: [string, string][] }) {}
      forEach(cb: (v: string, k: string) => void) {
        for (const [k, v] of this.f.fields ?? []) cb(v, k);
      }
    },
    performance: { now: () => now },
    // A promise the test settles by hand (respond, fail), synchronously, so the clock decides.
    fetch: (input: string) => {
      fetched.push(String(input));
      const cbs: [(v: unknown) => void, (e: unknown) => void][] = [];
      waiting.push(cbs);
      const promise = {
        then(ok: (v: unknown) => void, bad: (e: unknown) => void) {
          cbs.push([ok, bad]);
          return promise;
        },
      };
      return promise;
    },
    scrollY: 0,
    innerHeight: 800,
    scrollTo(o: { top: number }) {
      scrolls.push(o.top);
      w.scrollY = Math.max(0, Math.min(o.top, height.value + room() - w.innerHeight));
    },
    location: { href: `${ORIGIN}/dashboards/districts/wa-lower?y=1`, origin: ORIGIN, assign: (h: string) => loads.push(`assign:${h}`) },
    __kKeepScroll: (h: string) => kept.push(h),
    addEventListener(name: string, fn: (e: FakeEvent) => void) {
      bubble.set(name, [...(bubble.get(name) ?? []), fn]);
    },
    setTimeout(fn: () => void, ms: number) {
      timers.push({ fn, at: now + ms, id: nextId });
      return nextId++;
    },
    clearTimeout(id: number) {
      timers = timers.filter((t) => t.id !== id);
    },
  };
  run(w, d, TOGGLE_GUARD_MS);
  const api = w.__kToggle as ToggleGuardApi;
  /** Dispatches as the browser would; returns the event. */
  const fire = (name: string, fields: Record<string, unknown>) => {
    const e = new FakeEvent(fields);
    for (const fn of capture.get(name) ?? []) {
      fn(e);
      if (e.stopped) return e;
    }
    // React's root listener: a hydrated link's onClick, or a hydrated form's onSubmit.
    const t = e.target as FakeElement | null;
    const own = name === "click" ? t?.closest?.("a[href]") : name === "submit" ? t : null;
    if (own?.onClick) own.onClick(e);
    for (const fn of bubble.get(name) ?? []) fn(e);
    return e;
  };
  /** Moves the clock, running every timer that comes due, in order. */
  const advance = (ms: number) => {
    const end = now + ms;
    for (;;) {
      const due = timers.filter((t) => t.at <= end).sort((x, y) => x.at - y.at)[0];
      if (!due) break;
      timers = timers.filter((t) => t !== due);
      now = due.at;
      due.fn();
    }
    now = end;
  };
  /** A link; its click() goes back through the page, as HTMLElement.click() does. */
  const link = (href: string, attrs: Record<string, string> = {}, parent?: FakeElement) => {
    const a = new FakeElement("A", { href, ...attrs }) as FakeElement & { click: () => FakeEvent };
    a.click = () => {
      const e = fire("click", { target: a });
      if (!e.prevented) loads.push(href);
      return e;
    };
    parent?.append(a);
    return a;
  };
  /** A reader's plain (or modified) click. */
  const userClick = (a: FakeElement & { click: () => FakeEvent }, extra: Record<string, unknown> = {}) => {
    const e = fire("click", { target: a, ...extra });
    if (!e.prevented) loads.push(a.getAttribute("href") ?? "");
    return e;
  };
  /** The router's navigation, as Next does it: an RSC request for the address at once, and the
   * address itself once the new page commits (after `commitMs`, or never). */
  const rsc = (href: string, headers: Record<string, string> = { RSC: "1" }) => {
    const u = new URL(href, ORIGIN);
    u.searchParams.set("_rsc", "x1y2z");
    (w.fetch as (i: string, init: unknown) => unknown)(u.href, { headers });
  };
  /** Every request still waiting gets its response (headers); the body is never read. */
  const respond = () => waiting.splice(0).forEach((cbs) => cbs.forEach(([ok]) => ok({ ok: true })));
  /** Every request still waiting fails (a network error, or an abort). */
  const fail = () => waiting.splice(0).forEach((cbs) => cbs.forEach(([, bad]) => bad(new Error("aborted"))));
  const go = (href: string) => {
    (w.location as { href: string }).href = new URL(href, ORIGIN).href;
  };
  /** The page moves the window by itself (a fallback shown, a layout change), and the browser
   * fires a scroll event. */
  const moveTo = (y: number) => {
    w.scrollY = y;
    fire("scroll", {});
  };
  return { w, root, api, fire, advance, link, userClick, loads, kept, fetched, scrolls, height, vars, rsc, respond, fail, go, moveTo, timers: () => timers };
}

/** A navigation that commits: an RSC request for the address, its response, and the address. */
const navigate = (p: ReturnType<typeof page>, href: string) => {
  p.rsc(href);
  p.respond();
  p.go(href);
};
/** The router's handler, as Segmented's Link has once hydrated: it takes the click in place and
 * navigates there. */
const routed: string[] = [];
const router = (p: ReturnType<typeof page>, href: string) => (e: FakeEvent) => {
  e.preventDefault();
  routed.push(href);
  navigate(p, href);
};
/** The router's push, as ToggleGuard hands it over: it navigates there. */
const pusher = (p: ReturnType<typeof page>) => vi.fn((href: string) => navigate(p, href));

function seg(p: ReturnType<typeof page>) {
  const nav = new FakeElement("NAV", { class: "seg", "aria-label": "Position" });
  const all = p.link("/w/acme/insights?pos=all", { [TOGGLE_ATTR]: "", "aria-current": "page" }, nav);
  const support = p.link("/w/acme/insights?pos=support", { [TOGGLE_ATTR]: "" }, nav);
  return { nav, all, support };
}

describe("the toggle guard script", () => {
  it("parses as the layout sends it", () => {
    expect(() => new Function(TOGGLE_GUARD_SCRIPT)).not.toThrow();
  });

  it("holds a segment clicked before anything hydrates and replays it through its own handler", () => {
    routed.length = 0;
    const p = page();
    const { all, support } = seg(p);
    const e = p.userClick(support);
    expect(e.prevented).toBe(true);
    expect(p.loads).toEqual([]);
    expect(support.getAttribute("aria-busy")).toBe("true");
    // The segment shows the choice at once.
    expect(support.getAttribute("aria-current")).toBe("page");
    expect(all.hasAttribute("aria-current")).toBe(false);
    const push = vi.fn();
    p.api.hydrated(push);
    support.hydrate(router(p, "/w/acme/insights?pos=support"));
    p.advance(TOGGLE_POLL_MS);
    expect(routed).toEqual(["/w/acme/insights?pos=support"]);
    expect(push).not.toHaveBeenCalled();
    expect(p.loads).toEqual([]);
    expect(support.hasAttribute("aria-busy")).toBe(false);
    // Taken: no page load later either.
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(p.loads).toEqual([]);
  });

  it("keeps holding after the root hydrates, until the link itself has hydrated (the K-673 bug)", () => {
    routed.length = 0;
    const p = page();
    const push = vi.fn();
    p.api.hydrated(push);
    expect(p.root.hasAttribute(HYDRATED_ATTR)).toBe(true);
    const { support } = seg(p);
    // The root's effect has run; the content's Suspense boundary has not hydrated.
    expect(p.userClick(support).prevented).toBe(true);
    p.advance(3000);
    expect(routed).toEqual([]);
    expect(p.loads).toEqual([]);
    support.hydrate(router(p, "/w/acme/insights?pos=support"));
    p.advance(TOGGLE_POLL_MS);
    expect(routed).toEqual(["/w/acme/insights?pos=support"]);
    expect(push).not.toHaveBeenCalled();
    p.advance(TOGGLE_GUARD_MS);
    expect(p.loads).toEqual([]);
  });

  it("holds a pager link, a data-hold-nav link, and a link in a data-hold-nav row, unmarked otherwise", () => {
    const p = page();
    const pager = new FakeElement("NAV", { class: "pager" });
    const row = new FakeElement("NAV", { [HOLD_NAV_ATTR]: "" });
    const cases = [
      p.link("/bills?page=2", {}, pager),
      p.link("/w/acme/people?person=7", {}, row),
      p.link("/dashboards?columns=more", { [HOLD_NAV_ATTR]: "" }),
      p.link("/bills?page=3", { "data-keep-scroll": "" }),
    ];
    for (const a of cases) expect(p.userClick(a).prevented).toBe(true);
    expect(p.loads).toEqual([]);
  });

  it("never touches another link, a modified click, a new tab, a download, another site, or an anchor", () => {
    const p = page();
    const { support } = seg(p);
    expect(p.userClick(p.link("/people")).prevented).toBe(false);
    for (const extra of [{ metaKey: true }, { ctrlKey: true }, { shiftKey: true }, { altKey: true }, { button: 1 }]) {
      expect(p.userClick(support, extra).prevented).toBe(false);
    }
    const blank = p.link("/bills?page=2", { [TOGGLE_ATTR]: "" });
    blank.target = "_blank";
    expect(p.userClick(blank).prevented).toBe(false);
    expect(p.userClick(p.link("/x.csv", { [TOGGLE_ATTR]: "", download: "" })).prevented).toBe(false);
    expect(p.userClick(p.link("https://example.org/?a=1", { [TOGGLE_ATTR]: "" })).prevented).toBe(false);
    expect(p.userClick(p.link("#map", { [TOGGLE_ATTR]: "" })).prevented).toBe(false);
    expect(p.timers()).toEqual([]);
  });

  it("keeps only the latest click", () => {
    routed.length = 0;
    const p = page();
    const { all, support } = seg(p);
    const pager = new FakeElement("NAV", { class: "pager" });
    const next = p.link("/w/acme/insights?page=2", {}, pager);
    p.userClick(support);
    p.userClick(next);
    expect(support.hasAttribute("aria-busy")).toBe(false);
    p.api.hydrated(vi.fn());
    for (const a of [all, support]) a.hydrate(router(p, a.getAttribute("href")!));
    next.hydrate(router(p, "/w/acme/insights?page=2"));
    p.advance(TOGGLE_POLL_MS);
    expect(routed).toEqual(["/w/acme/insights?page=2"]);
  });

  it("does nothing to a click on a hydrated link: its own handler takes it", () => {
    routed.length = 0;
    const p = page();
    const { support } = seg(p);
    support.hydrate(router(p, "/w/acme/insights?pos=support"));
    const e = p.userClick(support);
    expect(e.stopped).toBe(false);
    expect(routed).toEqual(["/w/acme/insights?pos=support"]);
    expect(support.hasAttribute("aria-busy")).toBe(false);
    expect(p.timers()).toEqual([]);
  });

  it("stops a hydrated view switch that nothing took, and sends it to the router after a few misses", () => {
    const p = page();
    const push = pusher(p);
    p.api.hydrated(push);
    const { support } = seg(p);
    // React has drawn the link but not committed it: no handler runs yet.
    support.hydrate(null);
    const e = p.userClick(support);
    expect(e.prevented).toBe(true);
    expect(p.loads).toEqual([]);
    p.advance(TOGGLE_POLL_MS * (TOGGLE_MISSES + 2));
    expect(push).toHaveBeenCalledTimes(1);
    expect(push).toHaveBeenCalledWith("/w/acme/insights?pos=support");
    expect(p.loads).toEqual([]);
    p.advance(TOGGLE_GUARD_MS);
    expect(p.loads).toEqual([]);
  });

  it("sends the address to the router when the held link has left the page", () => {
    const p = page();
    const { support } = seg(p);
    p.userClick(support);
    support.isConnected = false;
    p.advance(TOGGLE_POLL_MS * 3);
    const push = pusher(p);
    p.api.hydrated(push);
    p.advance(TOGGLE_POLL_MS);
    expect(push).toHaveBeenCalledWith("/w/acme/insights?pos=support");
    p.advance(TOGGLE_GUARD_MS);
    expect(p.loads).toEqual([]);
  });

  it("loads the address as a plain page 10 s after the click if the page never hydrates", () => {
    const p = page();
    const { support } = seg(p);
    p.userClick(support);
    p.advance(TOGGLE_GUARD_MS - 1);
    expect(p.loads).toEqual([]);
    p.advance(1);
    expect(p.loads).toEqual(["assign:/w/acme/insights?pos=support"]);
    expect(p.kept).toEqual(["/w/acme/insights?pos=support"]);
    expect(support.hasAttribute("aria-busy")).toBe(false);
    // The guard is off for good: a later click is the browser's.
    expect(p.userClick(support).prevented).toBe(false);
  });

  it("counts the 10 s from the latest click", () => {
    const p = page();
    const { all, support } = seg(p);
    p.userClick(support);
    p.advance(6000);
    p.userClick(all);
    p.advance(6000);
    expect(p.loads).toEqual([]);
    p.advance(4000);
    expect(p.loads).toEqual(["assign:/w/acme/insights?pos=all"]);
  });

  it("holds the submit of a marked GET form until the form hydrates, then submits it again", () => {
    const p = page();
    const submitted: unknown[] = [];
    const form = new FakeElement("FORM", { "data-keep-scroll": "" }) as FakeElement & { requestSubmit: (s?: unknown) => void };
    const button = { form };
    form.requestSubmit = (s?: unknown) => {
      const e = p.fire("submit", { target: form, submitter: s });
      if (!e.prevented) submitted.push(s);
    };
    expect(p.fire("submit", { target: form, submitter: button }).prevented).toBe(true);
    p.api.hydrated(vi.fn());
    p.advance(TOGGLE_POLL_MS * 3);
    expect(submitted).toEqual([]);
    form.hydrate(null);
    p.advance(TOGGLE_POLL_MS);
    expect(submitted).toEqual([button]);
    // A hydrated form, a POST form, or an unmarked form is never held.
    expect(p.fire("submit", { target: form }).prevented).toBe(false);
    const q = page();
    expect(q.fire("submit", { target: new FakeElement("FORM", { "data-keep-scroll": "", method: "post" }) }).prevented).toBe(false);
    expect(q.fire("submit", { target: new FakeElement("FORM") }).prevented).toBe(false);
  });

  it("keeps a native menu's early choice for the hydrated menu to take, once", () => {
    const p = page();
    const select = new FakeElement("SELECT", { [TOGGLE_ATTR]: "" }) as FakeElement & { value: string };
    select.value = "resolutions";
    const other = new FakeElement("SELECT", { [TOGGLE_ATTR]: "" });
    expect(p.fire("change", { target: select }).prevented).toBe(false);
    p.api.hydrated(vi.fn());
    expect(p.api.take(other as unknown as Element)).toBeNull();
    expect(p.api.take(select as unknown as Element)).toBe("resolutions");
    expect(p.api.take(select as unknown as Element)).toBeNull();
    const q = page();
    const plain = new FakeElement("SELECT") as FakeElement & { value: string };
    plain.value = "x";
    q.fire("change", { target: plain });
    expect(q.api.take(plain as unknown as Element)).toBeNull();
  });

  it("names every view switch in one selector, for the page skeleton to skip", () => {
    for (const part of [`[${TOGGLE_ATTR}]`, "[data-keep-scroll]", `[${HOLD_NAV_ATTR}]`, "nav.seg", "nav.pager"]) {
      expect(VIEW_SWITCH_SELECTOR).toContain(part);
    }
  });
});

// K-675 (decision 0673): next/link can take a replayed click while Next's router is still starting
// and never navigate (seen in production). The guard confirms each replay: the address arrives, or
// an RSC request for it begins; otherwise it pushes through the router, and it holds the scroll.
describe("a replayed click is confirmed, retried, and keeps the place (K-675)", () => {
  const SUPPORT = "/w/acme/insights?pos=support";
  /** next/link while the router cannot navigate yet: it takes the click and nothing happens. */
  const swallow = (e: FakeEvent) => e.preventDefault();

  /** A segment clicked at y=7570 before hydration, then the root hydrates with `push`. */
  function held(push: (href: string) => void, y = 7570) {
    const p = page();
    const { support } = seg(p);
    p.w.scrollY = y;
    expect(p.userClick(support).prevented).toBe(true);
    p.api.hydrated(push);
    return { p, support };
  }

  it("pushes through the router about 400 ms after a swallowed replay, once, when the push navigates", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    push.mockImplementation((h: string) => navigate(p, h));
    support.hydrate(swallow);
    p.advance(TOGGLE_POLL_MS); // the replay
    expect(p.loads).toEqual([]);
    p.advance(TOGGLE_RETRY_MS - TOGGLE_POLL_MS);
    expect(push).not.toHaveBeenCalled();
    p.advance(TOGGLE_POLL_MS * 2);
    expect(push).toHaveBeenCalledTimes(1);
    expect(push).toHaveBeenCalledWith(SUPPORT);
    expect(p.fetched).toEqual([`${ORIGIN}${SUPPORT}&_rsc=x1y2z`]);
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(push).toHaveBeenCalledTimes(1);
    expect(p.loads).toEqual([]);
  });

  it("keeps pushing every 400 ms while nothing starts, then loads the page at 10 s", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    support.hydrate(swallow);
    p.advance(TOGGLE_POLL_MS);
    p.advance(TOGGLE_RETRY_MS * 3 + TOGGLE_POLL_MS * 3);
    expect(push).toHaveBeenCalledTimes(3);
    // The fourth push navigates: no fifth, no page load.
    push.mockImplementation((h: string) => navigate(p, h));
    p.advance(TOGGLE_RETRY_MS);
    expect(push).toHaveBeenCalledTimes(4);
    p.advance(TOGGLE_GUARD_MS);
    expect(push).toHaveBeenCalledTimes(4);
    expect(p.loads).toEqual([]);

    const q = held(vi.fn());
    q.support.hydrate(swallow);
    q.p.advance(TOGGLE_GUARD_MS - 1);
    expect(q.p.loads).toEqual([]);
    q.p.advance(1);
    expect(q.p.loads).toEqual([`assign:${SUPPORT}`]);
  });

  it("sends nothing more and never loads the page once the replay's address arrives", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    support.hydrate(router(p, SUPPORT));
    p.advance(TOGGLE_POLL_MS);
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(push).not.toHaveBeenCalled();
    expect(p.loads).toEqual([]);
  });

  it("counts the address arriving, with no request, as started", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    support.hydrate((e) => {
      e.preventDefault();
      // A navigation from the prefetch cache: no request, the address changes when it commits.
      (p.w.setTimeout as (f: () => void, ms: number) => number)(() => p.go(SUPPORT), TOGGLE_RETRY_MS - 100);
    });
    p.advance(TOGGLE_POLL_MS);
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(push).not.toHaveBeenCalled();
    expect(p.loads).toEqual([]);
  });

  it("does not count a prefetch of the address, or a request made before the replay", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    p.rsc(SUPPORT); // before the replay
    support.hydrate((e) => {
      e.preventDefault();
      p.rsc(SUPPORT, { RSC: "1", "Next-Router-Prefetch": "1" });
    });
    p.advance(TOGGLE_POLL_MS);
    p.advance(TOGGLE_RETRY_MS + TOGGLE_POLL_MS);
    expect(push).toHaveBeenCalledTimes(1);
  });

  it("knows an RSC request in flight by its header alone, whatever the order of its query, and waits on it", () => {
    const push = vi.fn();
    const p = page();
    const a = p.link("/w/acme/insights?pos=support&view=chart", { [TOGGLE_ATTR]: "" }, new FakeElement("NAV", { class: "seg" }));
    p.userClick(a);
    p.api.hydrated(push);
    a.hydrate((e) => {
      e.preventDefault();
      (p.w.fetch as (i: string, init: unknown) => void)(`${ORIGIN}/w/acme/insights?view=chart&pos=support`, { headers: { rsc: "1" } });
    });
    p.advance(TOGGLE_POLL_MS);
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(push).not.toHaveBeenCalled();
    expect(p.loads).toEqual([]);
  });

  it("puts the window back when the page moves it after the replay", () => {
    const { p, support } = held(vi.fn());
    support.hydrate(router(p, SUPPORT));
    p.advance(TOGGLE_POLL_MS);
    // A fallback or a commit takes the window to the top.
    p.moveTo(0);
    expect(p.w.scrollY).toBe(7570);
    p.advance(500);
    p.go(SUPPORT);
    p.advance(TOGGLE_POLL_MS);
    p.moveTo(10);
    expect(p.w.scrollY).toBe(7570);
    // Until 1.5 s after the address arrives, then the window is the reader's again.
    p.advance(TOGGLE_HOLD_MS);
    p.moveTo(10);
    expect(p.w.scrollY).toBe(10);
    expect(p.scrolls).toEqual([7570, 7570]);
  });

  it("also holds the place on a click held by the router's push", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    push.mockImplementation((h: string) => p.rsc(h));
    support.hydrate(swallow);
    p.advance(TOGGLE_POLL_MS + TOGGLE_RETRY_MS + TOGGLE_POLL_MS);
    expect(push).toHaveBeenCalledTimes(1);
    p.moveTo(0);
    expect(p.w.scrollY).toBe(7570);
  });

  it("holds the place through retries, until the hold after the address arrives", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    // Each push fetches the page and is dropped, until the third, which navigates.
    push.mockImplementation((h: string) => {
      p.rsc(h);
      p.respond();
      if (push.mock.calls.length === 3) p.go(h);
    });
    support.hydrate(swallow);
    p.advance(TOGGLE_POLL_MS + TOGGLE_RETRY_MS + TOGGLE_POLL_MS);
    expect(push).toHaveBeenCalledTimes(1);
    for (const n of [2, 3]) {
      p.moveTo(0);
      expect(p.w.scrollY).toBe(7570);
      p.advance(TOGGLE_STALL_MS + TOGGLE_POLL_MS);
      expect(push).toHaveBeenCalledTimes(n);
    }
    p.moveTo(0);
    expect(p.w.scrollY).toBe(7570);
    p.advance(TOGGLE_HOLD_MS + TOGGLE_POLL_MS);
    p.moveTo(0);
    expect(p.w.scrollY).toBe(0);
    expect(push).toHaveBeenCalledTimes(3);
    expect(p.loads).toEqual([]);
  });

  it("leaves the window alone once the reader has scrolled, tapped, or pressed a key", () => {
    for (const input of ["wheel", "touchmove", "keydown", "pointerdown"]) {
      const { p, support } = held(vi.fn());
      p.fire(input, {});
      support.hydrate(router(p, SUPPORT));
      p.advance(TOGGLE_POLL_MS);
      p.moveTo(0);
      expect(p.w.scrollY).toBe(0);
      expect(p.scrolls).toEqual([]);
    }
  });

  it("adds room under the footer when the new page is too short to keep the place", () => {
    const { p, support } = held(vi.fn());
    support.hydrate(router(p, SUPPORT));
    p.advance(TOGGLE_POLL_MS);
    p.height.value = 3000;
    p.moveTo(2200);
    expect(p.vars.get("--pager-hold")).toBe(`${7570 + 800 - 3000}px`);
    expect(p.w.scrollY).toBe(7570);
    // Once the hold is over, the room goes back as the reader scrolls up.
    p.go(SUPPORT);
    p.advance(TOGGLE_POLL_MS + TOGGLE_HOLD_MS);
    p.fire("wheel", {});
    p.moveTo(1000);
    expect(p.vars.has("--pager-hold")).toBe(false);
  });

  it("leaves a pager link's place to the pager's own hold", () => {
    const p = page();
    const pager = new FakeElement("NAV", { class: "pager" });
    const next = p.link("/w/acme/insights?page=2", {}, pager);
    p.w.scrollY = 7570;
    p.userClick(next);
    p.api.hydrated(vi.fn());
    next.hydrate(router(p, "/w/acme/insights?page=2"));
    p.advance(TOGGLE_POLL_MS);
    p.moveTo(7300);
    expect(p.w.scrollY).toBe(7300);
  });

  it("stops retrying once the reader clicks another link", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    support.hydrate(swallow);
    p.advance(TOGGLE_POLL_MS);
    const other = p.link("/people");
    other.hydrate(swallow);
    p.userClick(other);
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(push).not.toHaveBeenCalled();
    expect(p.loads).toEqual([]);
  });

  it("confirms a held GET form's replay the same way, pushing the address the form would load", () => {
    const push = vi.fn();
    const p = page();
    push.mockImplementation((h: string) => p.rsc(h));
    const form = new FakeElement("FORM", { "data-keep-scroll": "", action: "/w/acme/bills" }) as FakeElement & {
      requestSubmit: () => void;
      fields: [string, string][];
    };
    form.fields = [["type", "resolutions"]];
    form.requestSubmit = () => {
      const e = p.fire("submit", { target: form });
      if (!e.prevented) p.loads.push("submit");
    };
    p.w.scrollY = 4000;
    expect(p.fire("submit", { target: form }).prevented).toBe(true);
    p.api.hydrated(push);
    // next/form takes the submit, and the router does nothing yet.
    form.hydrate(swallow);
    p.advance(TOGGLE_POLL_MS);
    expect(push).not.toHaveBeenCalled();
    p.advance(TOGGLE_RETRY_MS + TOGGLE_POLL_MS);
    expect(push).toHaveBeenCalledTimes(1);
    expect(push).toHaveBeenCalledWith("/w/acme/bills?type=resolutions");
    p.moveTo(0);
    expect(p.w.scrollY).toBe(4000);
    p.respond();
    p.go("/w/acme/bills?type=resolutions");
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(push).toHaveBeenCalledTimes(1);
    expect(p.loads).toEqual([]);
  });

  it("leaves a replayed form that nothing took to the browser's own submit", () => {
    const push = vi.fn();
    const p = page();
    const form = new FakeElement("FORM", { "data-keep-scroll": "", action: "/w/acme/bills" }) as FakeElement & {
      requestSubmit: () => void;
    };
    form.requestSubmit = () => {
      const e = p.fire("submit", { target: form });
      if (!e.prevented) p.loads.push("submit");
    };
    p.fire("submit", { target: form });
    p.api.hydrated(push);
    form.hydrate(null);
    p.advance(TOGGLE_POLL_MS);
    expect(p.loads).toEqual(["submit"]);
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(push).not.toHaveBeenCalled();
    expect(p.loads).toEqual(["submit"]);
  });
});

// K-676 (decision 0674): an RSC request is not proof of a navigation. Next's action queue discards
// a pending navigation when another navigate or restore is dispatched, so a navigation sent during
// startup can fetch its page and never commit (seen in production). Only the address confirms.
describe("a held click is done only when its address arrives (K-676)", () => {
  const SUPPORT = "/w/acme/insights?pos=support";

  function held(push: (href: string) => void, y = 7570) {
    const p = page();
    const { support } = seg(p);
    p.w.scrollY = y;
    expect(p.userClick(support).prevented).toBe(true);
    p.api.hydrated(push);
    return { p, support };
  }
  /** next/link takes the replay and Next fetches the page, but the navigation is discarded. */
  const dropped = (p: ReturnType<typeof page>) => (e: FakeEvent) => {
    e.preventDefault();
    p.rsc(SUPPORT);
  };

  it("pushes again about 1.5 s after the response arrives when the address does not", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    support.hydrate(dropped(p));
    p.advance(TOGGLE_POLL_MS); // the replay, and its RSC request
    p.advance(200);
    p.respond(); // 200, headers in, at 230 ms
    p.advance(TOGGLE_STALL_MS - TOGGLE_POLL_MS);
    expect(push).not.toHaveBeenCalled();
    p.advance(TOGGLE_POLL_MS * 2);
    expect(push).toHaveBeenCalledTimes(1);
    expect(push).toHaveBeenCalledWith(SUPPORT);
    expect(p.loads).toEqual([]);
  });

  it("never retries while an RSC request for the address is in flight, however slow", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    support.hydrate(dropped(p));
    p.advance(TOGGLE_POLL_MS);
    p.advance(5000);
    expect(push).not.toHaveBeenCalled();
    p.respond();
    p.advance(TOGGLE_STALL_MS - TOGGLE_POLL_MS);
    expect(push).not.toHaveBeenCalled();
    push.mockImplementation((h: string) => navigate(p, h));
    p.advance(TOGGLE_POLL_MS * 2);
    expect(push).toHaveBeenCalledTimes(1);
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(push).toHaveBeenCalledTimes(1);
    expect(p.loads).toEqual([]);
  });

  it("counts a failed request as settled, and asks again after the same wait", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    support.hydrate(dropped(p));
    p.advance(TOGGLE_POLL_MS);
    p.fail();
    p.advance(TOGGLE_STALL_MS + TOGGLE_POLL_MS);
    expect(push).toHaveBeenCalledTimes(1);
  });

  it("sends nothing more once the address arrives", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    support.hydrate(dropped(p));
    p.advance(TOGGLE_POLL_MS);
    p.respond();
    p.advance(1000);
    p.go(SUPPORT); // the router commits late, but it commits
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(push).not.toHaveBeenCalled();
    expect(p.loads).toEqual([]);
  });

  it(`sends one click at most ${TOGGLE_SENDS} times, then loads the page at 10 s`, () => {
    const push = vi.fn();
    const { p, support } = held(push);
    // Every navigation fetches its page and is discarded.
    push.mockImplementation((h: string) => {
      p.rsc(h);
      p.respond();
    });
    support.hydrate((e) => {
      dropped(p)(e);
      p.respond();
    });
    p.advance(TOGGLE_GUARD_MS - 1);
    expect(push).toHaveBeenCalledTimes(TOGGLE_SENDS - 1);
    expect(p.loads).toEqual([]);
    p.advance(1);
    expect(p.loads).toEqual([`assign:${SUPPORT}`]);
    expect(push).toHaveBeenCalledTimes(TOGGLE_SENDS - 1);
  });

  it("holds the 10 s page load while a request for the address is in flight, and loads once none is", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    support.hydrate(dropped(p));
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(p.loads).toEqual([]);
    expect(push).not.toHaveBeenCalled();
    p.respond();
    p.advance(TOGGLE_RETRY_MS);
    expect(p.loads).toEqual([`assign:${SUPPORT}`]);
    expect(push).not.toHaveBeenCalled();
  });

  it("lets go when the address becomes another one (a redirect, or the reader went elsewhere)", () => {
    const push = vi.fn();
    const { p, support } = held(push);
    support.hydrate((e) => {
      e.preventDefault();
      p.rsc(SUPPORT);
      p.respond();
      p.go("/login?next=%2Fw%2Facme%2Finsights");
    });
    p.advance(TOGGLE_POLL_MS);
    p.advance(TOGGLE_GUARD_MS * 2);
    expect(push).not.toHaveBeenCalled();
    expect(p.loads).toEqual([]);
  });
});

describe("ToggleGuard", () => {
  it("hands the guard the router's push, which never scrolls", async () => {
    vi.resetModules();
    const push = vi.fn();
    const effects: (() => void)[] = [];
    vi.doMock("next/navigation", () => ({ useRouter: () => ({ push }) }));
    vi.doMock("react", async (orig) => ({ ...(await orig<typeof import("react")>()), useEffect: (fn: () => void) => effects.push(fn) }));
    const hydrated = vi.fn();
    const g = globalThis as unknown as { window?: unknown; document?: unknown };
    g.window = { __kToggle: { hydrated, take: () => null } };
    try {
      const { ToggleGuard } = await import("@/components/ToggleGuard");
      expect(ToggleGuard()).toBeNull();
      effects.forEach((fn) => fn());
      expect(hydrated).toHaveBeenCalledTimes(1);
      const go = hydrated.mock.calls[0]?.[0] as (href: string) => void;
      go("/w/acme/insights?pos=support");
      expect(push).toHaveBeenCalledWith("/w/acme/insights?pos=support", { scroll: false });
    } finally {
      delete g.window;
      vi.doUnmock("react");
      vi.doUnmock("next/navigation");
      vi.resetModules();
    }
  });
});

describe("every view switch outside nav.seg and nav.pager is marked (the K-673 audit)", () => {
  const root = join(__dirname, "..");
  const read = (f: string) => readFileSync(join(root, f), "utf8");
  // Each site, and a piece of the line that carries (or sits in the element that carries) the mark.
  const sites: [string, string][] = [
    ["components/Tabs.tsx", '<div ref={list} className="tablist" role="tablist" aria-label={label} onKeyDown={onKeyDown} data-hold-nav="">'],
    ["components/BillConnections.tsx", 'aria-pressed={mine}\n            data-hold-nav=""'],
    ["components/LawViews.tsx", 'aria-pressed={mine}\n      data-hold-nav=""'],
    ["components/InsightAttention.tsx", '<p className="note" data-week-more="" data-hold-nav="">'],
    ["app/(public)/dashboards/(index)/page.tsx", '<Link className="k-quiet" href={columnsHref} data-hold-nav="">'],
    ["app/(public)/people/(index)/page.tsx", '<QueryLink href={clearHref} keep={["color"]} data-hold-nav="">'],
    ["app/(public)/people/(index)/page.tsx", 'status: "all", page: null })} keep={["color"]} data-hold-nav="">'],
    ["app/(public)/people/[id]/page.tsx", '<Link href={href(freshBills) + "#bills"} data-hold-nav="">'],
    ["app/(public)/bills/(index)/page.tsx", '<Link href={filterHref(filters, {})} data-hold-nav="">'],
    ["app/(public)/hearings/page.tsx", '{ view: "past" })} data-hold-nav="">'],
    ["app/(public)/executive-orders/page.tsx", '<Link href={withQuery(PATH, {}, { j: p.abbr })} data-hold-nav="">'],
    ["app/(public)/executive-orders/page.tsx", '<Link href={clearHref} data-hold-nav="">'],
    ["app/(public)/executive-orders/page.tsx", '<Link href={PATH} data-hold-nav="">'],
    ["app/w/[ws]/history/page.tsx", '<div className="figures vh-figures" data-hold-nav="">'],
    ["app/w/[ws]/history/page.tsx", 'member: kept.member }, {})} data-hold-nav="">'],
    ["app/w/[ws]/people/page.tsx", '<nav className="feed-filter" aria-label="Legislator" data-hold-nav="">'],
    ["app/w/[ws]/insights/fiscal/page.tsx", '<nav className="row" aria-label="Roll-up for" data-hold-nav="">'],
  ];

  it.each(sites)("%s", (file, piece) => {
    expect(read(file)).toContain(piece);
  });

  it("the page skeleton never stands in for the page on a view switch", () => {
    const src = read("components/PageLoading.tsx");
    expect(src).toMatch(/if \(a\.closest\(VIEW_SWITCH_SELECTOR\)\) return;/);
  });
});
