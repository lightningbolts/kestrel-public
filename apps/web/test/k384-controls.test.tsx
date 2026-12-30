// K-384 (decision 0455): the search dialog, the keyboard shortcuts dialog, the menus, the sign-in and
// account pages, and the public pages with no board of their own, restyled to the Controls board.
// Every control, route, and word stays; the dialogs keep Neon's strings word for word.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { siteCss } from "./k377-css";

vi.mock("next/navigation", () => ({
  usePathname: () => "/bills",
  useRouter: () => ({ push: () => undefined, replace: () => undefined, refresh: () => undefined }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/actions/views", () => ({ recentBillsAction: async () => [] }));

const { SearchDialog, SeeAll } = await import("@/components/SearchDialog");
const { KeysHelp, SearchButton } = await import("@/components/Keyboard");
const { shortcutsFor } = await import("@/lib/keys");

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const css = siteCss();
const controls = read("app/styles/controls.css");
/** The body of the first rule whose selector list is exactly `selector`, across the whole stylesheet. */
const rule = (selector: string) => {
  const all = [...css.matchAll(new RegExp(`(?:^|\\n|\\}\\s*)${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\{([^}]*)\\}`, "g"))];
  return all.map((m) => m[1]).join(" ");
};
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&quot;/g, '"').replace(/&#x27;/g, "'");

describe("the search dialog, before typing (Controls board)", () => {
  const html = renderToStaticMarkup(<SearchDialog onClose={() => undefined} workspace={null} />);

  it("is a labelled modal with the field, Close, the hint, and the key line, in that order", () => {
    expect(html).toMatch(/^<dialog class="modal search" aria-labelledby="[^"]+-label" data-opened="pointer" data-by="pointer">/);
    const order = ["search-field", 'role="combobox"', "search-close", 'role="listbox"', "search-note", "search-keys"].map((s) => html.indexOf(s));
    expect(order.every((at) => at > 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
    expect(html).toContain('aria-label="Search results"');
  });

  // K-1026 (decision 0897): the placeholder and hint are the K-1026 copy brief's, word for word.
  it("keeps the brief's placeholder, hint, and key line word for word", () => {
    expect(html).toContain('placeholder="Search bills, laws, rules, people, or groups"');
    expect(text(html)).toContain(
      "Type a bill, law, or agency rule like HB 1427, RCW 82.04.272, or WAC 296-128-010. You can also search topics, legislators, committees, votes, or organizations like Microsoft.",
    );
    expect(text(html)).toContain("Up Down to move");
    expect(text(html)).toContain("Enter to open");
    expect(text(html)).toContain("Esc to close");
  });

  it("draws the glass at 18 px and adds no bill text row (K-386 adds it)", () => {
    expect(html).toMatch(/<svg aria-hidden="true" viewBox="0 0 16 16" width="18" height="18" class="search-icon">/);
    expect(html).not.toMatch(/bill text/i);
  });

  it("keeps the See all links, one per kind with a match", () => {
    const item = (kind: "bills" | "legislators") => ({ kind, id: "x", href: "/x", title: "x", context: "" });
    const see = renderToStaticMarkup(
      <SeeAll
        state={{ q: "lang" }}
        groups={[
          { kind: "bills", label: "Bills", items: [item("bills")] },
          { kind: "legislators", label: "Legislators", items: [item("legislators")] },
        ]}
        onClose={() => undefined}
      />,
    );
    expect(text(see)).toBe("See all bill resultsSee all legislator results");
  });
});

describe("the search dialog's look", () => {
  it("is a 680 px card with 16 px corners and the deep shadow, on tokens only", () => {
    expect(rule(".modal")).toContain("width: min(680px, calc(100vw - 32px))");
    expect(rule(".modal")).toContain("border-radius: 16px");
    expect(rule(".modal")).toContain("box-shadow: var(--shadow-dialog)");
  });

  it("has a rounded field with one rim and rounded result rows, the chosen one on --sunk with no side bar", () => {
    // K-433 (decision 0491): the field sits inside the dialog with one rim, not as a 60 px bar with a
    // rule under it and a navy outline around it.
    expect(rule(".search-field")).toContain("border: 1px solid var(--line-strong); border-radius: 12px;");
    expect(rule(".search-field")).not.toContain("border-bottom");
    expect(rule(".search-option")).toContain("border-radius: 10px");
    expect(rule('.search-option[aria-selected="true"]')).toBe(" background: var(--sunk); ");
    expect(rule(".search-group-head")).toContain("padding: 12px 12px 6px");
    expect(rule(".hit")).toContain("font-weight: 700");
  });

  it("keeps the bill number in ink and the title on one line, wrapping at phone width", () => {
    expect(rule(".search-line .bill-no")).toContain("color: var(--ink)");
    expect(rule(".search-title")).toContain("text-overflow: ellipsis");
    expect(controls).toMatch(/@media \(max-width: 900px\) \{\s*\.search-line \{ flex-wrap: wrap; \}\s*\.search-title \{ white-space: normal; \}/);
  });

  it("gives Close a 44 px target at 900 px and below, and hides the key line on a phone", () => {
    expect(controls).toMatch(/\.search-close\.btn\.link \{ display: inline-flex; align-items: center; min-height: 44px; \}/);
    expect(controls).toMatch(/\.search-keys, \.search-btn kbd \{ display: none; \}/);
  });
});

describe("the keyboard shortcuts dialog (Controls board)", () => {
  const BOARD = [
    "Search",
    "Search (Ctrl K on Windows and Linux)",
    "Next row in a list",
    "Previous row in a list",
    "Open the focused row or result; a bill opens in the preview",
    "Open the focused row's full page in a new tab (Ctrl Enter on Windows and Linux)",
    "Go to the workspace",
    "Go to Today, the workspace home",
    "Go to recent floor votes",
    "Go to the public home",
    "Show these shortcuts",
    "Close a menu or dialog",
  ];

  it("lists the app's twelve shortcuts, with the board's words", () => {
    expect(shortcutsFor("panel").map((s) => s.label)).toEqual(BOARD);
  });

  it("renders the heading, Close, one row per shortcut, and the closing note", () => {
    const html = renderToStaticMarkup(<KeysHelp onClose={() => undefined} />);
    expect(html).toMatch(/^<dialog class="modal keys-help" aria-labelledby="keys-help-title"><div class="keys-help-head"><h2 id="keys-help-title">Keyboard shortcuts<\/h2><button type="button" class="btn link"[^>]*>Close<\/button><\/div>/);
    expect(html.match(/<tr>/g)?.length).toBe(12);
    expect(html).toContain('<span class="keys-then"> then </span><kbd>W</kbd>');
    expect(text(html)).toContain("Shortcuts wait while you type in a field.");
  });

  it("draws ruled rows 18 px in from the card's edge, with the heading in the serif", () => {
    expect(rule(".keys-help-head")).toContain("padding: 16px 18px 8px");
    expect(rule(".keys-help-head h2")).toContain("var(--serif)");
    expect(rule(".keys-help .keys-table td")).toContain("padding: 9px 18px; border-top: 1px solid var(--line)");
  });

  it("keeps the header Search button with its / hint and its shortcuts", () => {
    const html = renderToStaticMarkup(<SearchButton />);
    expect(html).toContain('aria-keyshortcuts="/ Meta+K Control+K"');
    expect(html).toContain("<span>Search</span>");
    expect(html).toContain('<kbd aria-hidden="true">/</kbd>');
  });
});

describe("menus (Controls board)", () => {
  it("draws the address suggestions as a menu card with rounded rows", () => {
    const pop = rule(".addr-combo-pop");
    for (const v of ["border-radius: 14px", "box-shadow: var(--shadow-menu)", "padding: 6px", "background: var(--raised)"]) expect(pop).toContain(v);
    expect(rule(".addr-combo-pop li")).toContain("border-radius: 9px");
    expect(rule('.addr-combo-pop li[aria-selected="true"]')).toBe(" background: var(--sunk); ");
  });

  it("draws the alert bell's panel as a menu card, its button a 44 px target when narrow", () => {
    expect(rule(".bell-panel")).toContain("border-radius: 14px; box-shadow: var(--shadow-menu)");
    expect(rule(".bell-list a")).toContain("border-radius: 9px");
    expect(controls).toMatch(/\.bell-button \{ min-width: 44px; min-height: 44px; \}/);
  });

  it("names no color of its own: every color in controls.css is a token", () => {
    expect(controls.replace(/\/\*[\s\S]*?\*\//g, "")).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
  });
});

describe("the public header (K-384, header markup only)", () => {
  const layout = read("app/(public)/layout.tsx");

  it("keeps the grouped top-level links exactly, in order (K-888, decision 0789)", () => {
    expect(layout).toContain("<NavGroups entries={PUBLIC_NAV}");
    // The top-level row labels, with each group's pages in their popovers (covered by the K-888 test).
    const nav = read("components/NavGroup.tsx");
    expect(nav).toContain("entry.kind === \"link\"");
    const groups = read("components/PublicNav.ts");
    expect(groups).toContain('{ kind: "link", href: "/", label: "Home" }');
    expect(groups).toContain('label: "Legislators"');
    expect(groups).toContain('label: "Law"');
    expect(groups).toContain('label: "Explore"');
    expect(groups).toContain('{ kind: "link", href: "/for-organizations", label: "For organizations" }');
  });

  it("puts the Menu, then Search, then Sign in, as the workspace bar does (K-1083)", () => {
    const at = ["<SiteMenu groups={MENU} />", "<SearchButton />", 'href="/sign-in"'].map((s) => layout.indexOf(s));
    expect(at.every((i) => i > 0)).toBe(true);
    expect([...at].sort((a, b) => a - b)).toEqual(at);
  });
});

describe("sign in, invitation, and unsubscribe cards", () => {
  it("renders the sign-in page with its heading, Kestrel crumb, and today's words", async () => {
    const { AccountPage } = await import("@/components/AccountPage");
    const html = renderToStaticMarkup(<AccountPage heading="Sign in to Kestrel" query={{}} />);
    expect(html).toMatch(/^<main id="main" class="invite-card narrow"><h1>Sign in to Kestrel<\/h1><p class="crumbs"><a href="\/">Kestrel<\/a>, from Click Platforms<\/p>/);
    expect(text(html)).toContain("Use your Click account to sign in with Google, Apple, or email and password.");
    expect(text(html)).not.toContain("Kestrel accounts are Click accounts");
  });

  it("draws the card raised with 18 px corners and no rule, the heading at the section size", () => {
    const card = rule(".invite-card");
    for (const v of ["background: var(--raised)", "border: 0", "border-radius: 18px"]) expect(card).toContain(v);
    expect(rule(".invite-card h1")).toContain("font-size: var(--text-section)");
    expect(rule(".signin .btn")).toContain("width: 100%");
  });
});

describe("account sections without boxes", () => {
  it("lists who is signed in as label and value rows, with Sign out", async () => {
    const { AccountSignedIn, AccountWorkspaces, AccountAlerts } = await import("@/components/AccountSections");
    const signed = renderToStaticMarkup(<AccountSignedIn account={{ email: "a@b.test", name: "Ann", createdAt: new Date("2026-01-02T12:00:00Z") }} />);
    expect(signed).toContain('<h2 id="signed-in-h">Signed in as</h2>');
    expect(signed).toContain('<dl class="ac-dl">');
    expect(signed).toContain('<form class="mt-4" action="/auth/sign-out" method="post"><button class="btn small" type="submit">Sign out</button></form>');
    const ws = [{ slug: "acme", name: "Acme", role: "owner", plan: "team", alertsOn: 2, alertsPaused: 1 }] as never;
    const list = renderToStaticMarkup(<AccountWorkspaces workspaces={ws} />);
    expect(list).toContain('<div class="ac-flat scroll-x"><table class="t">');
    expect(renderToStaticMarkup(<AccountWorkspaces workspaces={[]} />)).toContain('<p class="ac-empty">');
    expect(renderToStaticMarkup(<AccountAlerts workspaces={ws} />)).toContain('<a href="/w/acme/settings/alerts">Your alerts</a>');
    for (const html of [signed, list]) expect(html).not.toMatch(/class="[^"]*\bbox\b/);
  });

  it("keeps the account page's sections in order inside one wrapper", () => {
    const page = read("app/account/page.tsx");
    const at = ["<AccountSignedIn", "<AccountWorkspaces", "<AccountPreferences", "<AccountAlerts", 'id="assistants"'].map((s) => page.indexOf(s));
    expect(at.every((i) => i > page.indexOf('<div className="ac-page">'))).toBe(true);
    expect([...at].sort((a, b) => a - b)).toEqual(at);
  });

  it("draws tables without a box: rules between rows, 14 px cells", () => {
    expect(rule(".ac-flat .t td")).toContain("padding: 14px 20px 14px 0; border-top: 1px solid var(--line)");
    expect(rule(".ac-empty")).toContain("border-radius: 14px");
  });
});

describe("For organizations and the crawler page", () => {
  it("renders the demos, then three plans, with no boxes (decision 0857)", async () => {
    const org = (await import("@/app/(public)/for-organizations/page")).default as () => React.ReactElement;
    const html = renderToStaticMarkup(org());
    expect(html.match(/<h1/g)).toHaveLength(1);
    const plans = html.slice(html.indexOf('id="plans"'), html.indexOf('id="faq"'));
    expect([...plans.matchAll(/<h3[^>]*>([^<]+)<\/h3>/g)].map((m) => m[1])).toEqual(["Advocate", "Team", "Firm", "Need seats for more than 50 people?"]);
    expect(html).not.toMatch(/class="[^"]*\bbox\b/);
  });

  it("renders the crawler page's facts as rows and its contact line", async () => {
    const bot = (await import("@/app/(public)/bot/page")).default as () => React.ReactElement;
    const html = renderToStaticMarkup(bot());
    expect(html).toContain("<h1>The Kestrel crawler</h1>");
    expect(html).toContain("<h2>How it behaves</h2>");
    expect(html).toContain('<dl class="ac-dl">');
    expect(html).toMatch(/<p class="ac-close">To report a problem/);
  });

  it("puts the health tables on the page without boxes", () => {
    for (const f of ["app/health/HealthTable.tsx", "app/health/McpUsageTable.tsx"]) {
      expect(read(f)).not.toContain('"box scroll-x');
      expect(read(f)).toContain('"ac-flat scroll-x');
    }
  });
});
