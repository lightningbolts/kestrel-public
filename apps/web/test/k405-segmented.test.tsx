// K-405 (decision 0463): every segmented control slides one thumb to the chosen segment, and a
// click marks its segment current at once, before the next page arrives.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

// A tiny state store, so the test can call Segmented as a function, click a segment through its
// props, and call it again, the way React would re-render it.
const store = vi.hoisted(() => ({ slots: [] as unknown[], next: 0, live: false }));
vi.mock("react", async (importOriginal) => {
  const react = await importOriginal<typeof import("react")>();
  return {
    ...react,
    useState: (<T,>(init: T) => {
      if (!store.live) return react.useState(init);
      const i = store.next++;
      if (!(i in store.slots)) store.slots[i] = init;
      const set = (v: T | ((p: T) => T)) => {
        store.slots[i] = typeof v === "function" ? (v as (p: T) => T)(store.slots[i] as T) : v;
      };
      return [store.slots[i] as T, set];
    }) as typeof react.useState,
  };
});
const area = vi.hoisted(() => ({ go: null as null | ((href: string, scroll?: boolean) => void) }));
vi.mock("@/components/NavArea", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/NavArea")>()),
  useNavArea: () => area.go,
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }), useSearchParams: () => null }));

import { Segmented } from "@/components/Segmented";
import { SegThumb, SEG_SELECTED } from "@/components/SegThumb";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const OPTIONS = [
  { value: "", label: "Both chambers", href: "/bills" },
  { value: "lower", label: "House", href: "/bills?chamber=lower" },
  { value: "upper", label: "Senate", href: "/bills?chamber=upper" },
];

/** One render of Segmented as a function, with the store's state. */
function call(props: Parameters<typeof Segmented>[0]): ReactElement<{ children: ReactNode[] }> {
  store.next = 0;
  return Segmented(props) as ReactElement<{ children: ReactNode[] }>;
}
type LinkProps = { href: string; prefetch?: boolean; "aria-current"?: string; onClick: (e: unknown) => void };
const links = (nav: ReactElement<{ children: ReactNode[] }>) =>
  (nav.props.children[1] as ReactElement<LinkProps>[]).map((l) => l.props);
const click = (l: LinkProps) => {
  const e = { metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, button: 0, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
  l.onClick(e);
  return e;
};

beforeEach(() => {
  store.slots = [];
  store.live = false;
  area.go = null;
});

describe("one thumb behind every segmented control", () => {
  it("Segmented draws the thumb first in its track, hidden from assistive technology", () => {
    const html = renderToStaticMarkup(<Segmented label="Chamber" current="upper" options={OPTIONS} />);
    expect(html).toMatch(/^<nav class="seg" aria-label="Chamber"><span class="seg-thumb" aria-hidden="true"><\/span><a /);
    expect(html.match(/seg-thumb/g)).toHaveLength(1);
    expect(html).toMatch(/<a aria-current="page" data-keep-scroll="" data-toggle="" href="\/bills\?chamber=upper">Senate<\/a>/);
  });

  it("every button group with the seg class carries the same thumb, and nothing else draws a track", () => {
    const files: string[] = [];
    const walk = (dir: string) => {
      for (const f of readdirSync(dir)) {
        const p = join(dir, f);
        if (statSync(p).isDirectory()) walk(p);
        else if (p.endsWith(".tsx")) files.push(p);
      }
    };
    walk(join(WEB, "components"));
    walk(join(WEB, "app"));
    const groups: string[] = [];
    for (const f of files) {
      const src = readFileSync(f, "utf8");
      for (const m of src.matchAll(/<(div|nav) className="seg[ "][^>]*>\n?(\s*)(\S[^\n]*)/g)) {
        groups.push(relative(WEB, f));
        expect(m[3], relative(WEB, f)).toBe("<SegThumb />");
      }
      // No other toggle look: k-seg had no users and stays unused.
      expect(src, relative(WEB, f)).not.toMatch(/className="k-seg/);
    }
    expect(groups.sort()).toEqual([
      "app/account/AssistantSetup.tsx",
      "components/BillGraph.tsx",
      "components/BillOpenSwitch.tsx",
      "components/ConnectionsExplorer.tsx",
      "components/ConnectionsExplorer.tsx",
      "components/DiffView.tsx",
      "components/GanttView.tsx",
      "components/MarkdownEditor.tsx",
      "components/Segmented.tsx",
      "components/StatuteWeb.tsx",
      "components/ThemeToggle.tsx",
      "components/landing/VersionSteps.tsx",
      "components/topics/CompareLaw.tsx",
    ]);
  });

  it("the thumb follows the current link or the pressed button", () => {
    expect(SEG_SELECTED).toBe(':scope > :is([aria-current="page"], [aria-pressed="true"])');
    expect(renderToStaticMarkup(<SegThumb />)).toBe('<span class="seg-thumb" aria-hidden="true"></span>');
  });

  it("places itself before paint, slides only on the reader's own change, and follows sizes and fonts", () => {
    const src = readFileSync(join(WEB, "components/SegThumb.tsx"), "utf8");
    expect(src).toContain("useLayoutEffect(");
    expect(src).toContain("place(false);");
    expect(src).toMatch(/new MutationObserver\([\s\S]*place\(performance\.now\(\) - lastInput < INPUT_WINDOW_MS\)/);
    expect(src).toMatch(/new ResizeObserver\(\(\) => place\(false\)\)/);
    expect(src).toContain("document.fonts?.ready.then(");
  });
});

describe("the thumb's styles", () => {
  const css = siteCss();
  const rule = (sel: string) => {
    const i = css.indexOf(`\n${sel} {`);
    expect(i, sel).toBeGreaterThan(-1);
    return css.slice(i, css.indexOf("}", i));
  };

  it("sits out of the grid flow, under the segments' text, and slides with a soft ease", () => {
    expect(css).toContain("\n.seg { position: relative; isolation: isolate; }");
    const thumb = rule(".seg > .seg-thumb");
    expect(thumb).toMatch(/position: absolute;[^}]*z-index: -1;[^}]*background: var\(--raised\);[^}]*box-shadow: var\(--shadow-raise\);/);
    expect(thumb).toMatch(/transition: transform 280ms cubic-bezier\(0\.32, 0\.72, 0, 1\), width 280ms [^)]+\), height 280ms/);
    expect(thumb).toContain("visibility: hidden;");
  });

  it("hands the raised look from the segment to the thumb only once a script placed it", () => {
    expect(rule(".seg[data-thumb] > .seg-thumb")).toContain("visibility: inherit;");
    expect(rule('.seg[data-thumb] > :is(a[aria-current="page"], button[aria-pressed="true"])')).toContain(
      "background: transparent; box-shadow: none;",
    );
    // Without scripts the segment still draws itself raised.
    expect(rule('.seg a[aria-current="page"]')).toContain("background: var(--raised)");
  });

  it("does not slide under reduced motion", () => {
    expect(css).toContain("@media (prefers-reduced-motion: reduce) { .seg > .seg-thumb { transition: none; } }");
  });
});

describe("a click marks its segment current before the next page arrives", () => {
  it("with onNavigate (the bill and people filters): current at once, the router still pending", () => {
    store.live = true;
    const push = vi.fn(); // a router that never finishes
    const props = { label: "Chamber", current: "", options: OPTIONS, onNavigate: push };
    const before = links(call(props));
    expect(before.map((l) => l["aria-current"])).toEqual(["page", undefined, undefined]);
    const e = click(before[2]!);
    expect(e.defaultPrevented).toBe(true);
    expect(push).toHaveBeenCalledWith("/bills?chamber=upper");
    // The server's answer has not come: `current` is still "", yet Senate is current.
    expect(links(call(props)).map((l) => l["aria-current"])).toEqual([undefined, undefined, "page"]);
    // Once the page's own `current` moves, it decides again (Back to House, say).
    expect(links(call({ ...props, current: "lower" })).map((l) => l["aria-current"])).toEqual([undefined, "page", undefined]);
  });

  it("as a plain link: current at once, and the link navigates as usual", () => {
    store.live = true;
    const props = { label: "View", current: "", options: OPTIONS };
    const e = click(links(call(props))[1]!);
    expect(e.defaultPrevented).toBe(false);
    expect(links(call(props))[1]!["aria-current"]).toBe("page");
  });

  it("a modified click opens the link and marks nothing", () => {
    store.live = true;
    const push = vi.fn();
    const props = { label: "Chamber", current: "", options: OPTIONS, onNavigate: push };
    links(call(props))[2]!.onClick({ metaKey: true, button: 0, preventDefault: () => {} });
    expect(push).not.toHaveBeenCalled();
    expect(links(call(props))[0]!["aria-current"]).toBe("page");
  });

  it("inside a NavArea, the area navigates, and a segment that navigates itself is not prefetched", () => {
    store.live = true;
    const go = vi.fn();
    area.go = go;
    const props = { label: "View", current: "", options: OPTIONS };
    const ls = links(call(props));
    expect(ls.every((l) => l.prefetch === false)).toBe(true);
    expect(click(ls[2]!).defaultPrevented).toBe(true);
    expect(go).toHaveBeenCalledWith("/bills?chamber=upper", false);
    area.go = null;
    expect(links(call(props)).every((l) => l.prefetch === undefined)).toBe(true);
    expect(links(call({ ...props, onNavigate: () => {} })).every((l) => l.prefetch === false)).toBe(true);
  });
});

// Keep the element helpers honest: the second child of the nav is the list of links.
it("Segmented's tree is the thumb, then the links", () => {
  store.live = true;
  const nav = call({ label: "x", current: "", options: OPTIONS });
  expect(isValidElement(nav.props.children[0]) && (nav.props.children[0] as ReactElement).type).toBe(SegThumb);
});
