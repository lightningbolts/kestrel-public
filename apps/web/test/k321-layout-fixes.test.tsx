// K-321 (decision 0394): dark mode's ordered scale, the date field's color scheme, the head's
// spacing, the segmented control's focus ring, the eyebrow's real separators, /health in the public
// frame, /account's footer and search, and the editor's position colors. Pure rendering and the
// stylesheet's text: no database.
import { readFileSync } from "node:fs";
import { Children, isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, refresh: () => {} }),
  usePathname: () => "/account",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/auth", () => ({ hasSession: async () => false }));

import { Eyebrow } from "@/components/Eyebrow";
import { KeyboardShortcuts, SearchButton } from "@/components/Keyboard";
import { PositionSelect } from "@/components/PositionSelect";
import { HealthTable } from "@/app/health/HealthTable";
import HealthLayout from "@/app/health/layout";
import PublicLayout from "@/app/(public)/layout";
import AccountLayout from "@/app/account/layout";
import { siteCss } from "./k377-css";

const CSS = siteCss();

/** The text of the block that opens at `start`, up to its matching close brace. */
function block(start: string): string {
  const at = CSS.indexOf(start);
  expect(at, start).toBeGreaterThanOrEqual(0);
  let depth = 0;
  for (let i = CSS.indexOf("{", at); i < CSS.length; i++) {
    if (CSS[i] === "{") depth++;
    else if (CSS[i] === "}" && --depth === 0) return CSS.slice(at, i + 1);
  }
  throw new Error(`unclosed block ${start}`);
}

/** Relative luminance and contrast, WCAG 2. */
function lum(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}
const contrast = (a: string, b: string) => {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (x! + 0.05) / (y! + 0.05);
};

describe("the stylesheet (K-321)", () => {
  const dark = [block("@media (prefers-color-scheme: dark)"), block(':root[data-theme="dark"]')];

  it("defines --s1 to --s4 in both dark blocks, ordered so the top step stands out most", () => {
    for (const b of dark) {
      const surface = /--surface:\s*(#[0-9a-f]{6})/i.exec(b)![1]!;
      const steps = [1, 2, 3, 4].map((n) => new RegExp(`--s${n}:\\s*(#[0-9a-f]{6})`, "i").exec(b)?.[1]);
      expect(steps.every(Boolean)).toBe(true);
      const ratios = steps.map((s) => contrast(s!, surface));
      for (const r of ratios) expect(r).toBeGreaterThanOrEqual(3);
      expect([...ratios].sort((a, b) => a - b)).toEqual(ratios);
    }
    // Both blocks hold the same values.
    const values = dark.map((b) => [1, 2, 3, 4].map((n) => new RegExp(`--s${n}:\\s*(#[0-9a-f]{6})`).exec(b)![1]));
    expect(values[0]).toEqual(values[1]);
  });

  it("leaves a date field's color scheme to the root, which the footer switch sets", () => {
    expect(CSS).not.toMatch(/input\[type="date"\]\s*\{[^}]*color-scheme/);
  });

  it("keeps the head's 24 px over the first section", () => {
    expect(CSS).toMatch(/\.head \+ \.section \{ margin-top: 0; \}/);
  });

  it("draws a segment's focus ring inside it, where overflow: hidden cannot clip it", () => {
    expect(CSS).toMatch(/\.seg a, \.seg button \{ outline-offset: -2px; \}/);
    expect(CSS).not.toMatch(/\.pick-menu button[^{]*\{[^}]*outline: none/);
  });

  it("gives the editor's position button its grade's color over .sel > button's ink", () => {
    expect(CSS).toMatch(/\.sel > button:is\([^)]*\.pos-support[^)]*\) \{ color: var\(--navy\);/);
    expect(CSS).toMatch(/\.sel > button:is\([^)]*\.pos-oppose[^)]*\) \{ color: var\(--amber-ink\);/);
  });
});

describe("Eyebrow (K-321)", () => {
  it("puts a comma and a space between parts as text, so no two parts run together", () => {
    const html = renderToStaticMarkup(
      <Eyebrow parts={[<span key="b" className="bill-no">HB 1772</span>, "2026 Regular Session", null, "Senate"]} />,
    );
    const text = html.replace(/<[^>]+>/g, "");
    expect(text).toBe("HB 1772, 2026 Regular Session, Senate");
    expect(text).not.toContain("17722026");
  });
});

const REPORT = {
  asOf: new Date("2026-11-20T12:00:00Z"),
  adapters: [
    {
      adapter: "bill-data",
      jurisdiction_id: "ocd-jurisdiction/country:us/state:wa/government",
      status: "ok" as const,
      last_success: new Date("2026-11-20T11:00:00Z"),
      last_started: null,
      target_seconds: 3600,
      lag_seconds: 0,
      failed_runs_24h: 1,
      recent_failures: [{ started_at: "2026-11-20T10:00:00+00:00", finished_at: null, status: "failed" }],
    },
  ],
};

describe("/health (K-321)", () => {
  const html = renderToStaticMarkup(<HealthTable report={REPORT} />);
  const text = html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'");

  it("renders in PageShell with its crumbs and a section for failed runs", () => {
    expect(html).toMatch(/^<main id="main" class="page">/);
    expect(html).toContain('<nav aria-label="Breadcrumb"');
    expect(text).toMatch(/Kestrel\s*\/ Ingestion health/);
    expect(html).toContain('<section class="section" aria-labelledby="failed-runs">');
    expect(html).toContain('<td class="num">1</td>');
  });

  it("names no database table, and words its source as copy C-10", () => {
    expect(text).not.toMatch(/\bingest\./);
    expect(text).toContain(
      "Source: Kestrel's adapter run log and freshness targets, checked every 5 minutes. Backfill runs are excluded.",
    );
    expect(text).toContain("As of Nov 20, 2026");
  });

  it("sits in the public site's header and footer", () => {
    expect(HealthLayout).toBe(PublicLayout);
  });
});

function contains(node: ReactNode, type: unknown): boolean {
  let found = false;
  Children.forEach(node, (child) => {
    if (found || !isValidElement(child)) return;
    const el = child as ReactElement<{ children?: ReactNode }>;
    if (el.type === type || contains(el.props.children, type)) found = true;
  });
  return found;
}

describe("/account (K-321)", () => {
  it("ends with the site footer", () => {
    const html = renderToStaticMarkup(<AccountLayout>page</AccountLayout>);
    expect(html).toMatch(/^page/);
    expect(html).toContain('<footer class="site-foot">');
  });

  it("mounts the keyboard shortcuts, which open search on the event its Search button sends", () => {
    expect(contains(AccountLayout({ children: "page" }), KeyboardShortcuts)).toBe(true);
    const sent: string[] = [];
    const target = new EventTarget();
    target.addEventListener("kestrel:open-search", (e) => sent.push(e.type));
    vi.stubGlobal("window", target);
    try {
      const button = SearchButton() as ReactElement<{ onClick: () => void }>;
      button.props.onClick();
    } finally {
      vi.unstubAllGlobals();
    }
    expect(sent).toEqual(["kestrel:open-search"]);
    const source = readFileSync(new URL("../components/Keyboard.tsx", import.meta.url), "utf8");
    expect(source).toMatch(/window\.addEventListener\(OPEN_SEARCH, open\)/);
  });
});

describe("PositionSelect (K-321)", () => {
  it("draws the button with its grade's class and swatch", () => {
    const html = renderToStaticMarkup(
      <PositionSelect value="oppose_unless_amended" stamp={null} label="Position" onChange={async () => ({ ok: true })} />,
    );
    expect(html).toMatch(/<button[^>]*class="pos-mark pos-oppose_unless_amended"/);
  });
});
