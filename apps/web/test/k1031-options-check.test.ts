// K-1031 (decision 0902): what a list of options must have. AGENTS.md section 8 names the shared parts.
// This fails when a component
//   - draws a listbox or a menu without the sliding highlight (lib/glide.ts),
//   - ships a stock select, datalist, date field or search clear button, or
//   - fetches as the reader types without the shared searching state (components/Searching.tsx), or
//   - loads a list from a filter form without the shared list panel (components/ListPanel.tsx, K-1035).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { WEB, appSources, code, stockControls } from "./app-sources";

type Rule = "glide" | "searching" | "list";
/** The only ways out. Each says why, and one that is no longer needed fails too. */
const EXCEPTIONS: { file: string; rule: Rule; reason: string }[] = [
  {
    file: "components/SearchDialog.tsx",
    rule: "searching",
    reason: "The searching state was drawn here first and has the same classes. K-1026 owns the file; it moves to components/Searching.tsx after that merges.",
  },
];

const GLIDE = /\b(useListGlide|useMarkedGlide|useHoverGlide)\(|<(GlideGroup|RowGlide)\b/;
// `[role="menu"]` in a selector draws nothing.
const LIST = /(?<!\[)\brole(?:=\{?|:\s*)["'`](?:listbox|menu)["'`]/;
const TYPED = /\brole(?:=\{?|:\s*)["'`]combobox["'`]|\btype=["']search["']/;
const SEARCHING = /import \{[^}]*\bSearchSpinner\b[^}]*\} from "(?:@\/components|\.{1,2}(?:\/[\w.-]+)*)\/Searching"/;

// A form whose choices load the page again in a transition, or a list panel drawn by hand.
const LOADS = /\buse(Transition|ListLoad)\(/;
const GOES = /\brouter\.(push|replace)\(/;
const FORM = /<form\b|\binstanceof HTMLFormElement\b/;
const HAND_PANEL = /className="[^"]*\blist-panel\b[^"]*"[^>]*\baria-busy=/;
const LIST_PARTS = /<ListPanel\b[^>]*\bpending=\{|<SearchingSign\b[^>]*\bpending=\{/;

/** What one component's source is missing. */
function missing(source: string): Rule[] {
  const text = code(source);
  const out: Rule[] = [];
  if (LIST.test(text) && !GLIDE.test(text)) out.push("glide");
  if (TYPED.test(text) && /\bfetch\(/.test(text) && !(SEARCHING.test(text) && /<SearchSpinner\b/.test(text) && /aria-busy=/.test(text))) out.push("searching");
  const shared = /export function ListPanel\b/.test(text);
  if (!shared && (HAND_PANEL.test(text) || (LOADS.test(text) && GOES.test(text) && FORM.test(text) && !LIST_PARTS.test(text)))) out.push("list");
  return out;
}

const files = appSources().filter((f) => f.endsWith(".tsx"));
const read = (f: string) => readFileSync(join(WEB, f), "utf8");

describe("K-1031: every list of options works as Kestrel's do", () => {
  it("slides one highlight in each listbox and menu, and shows each search under way", () => {
    const found = files.flatMap((f) => missing(read(f)).map((rule) => `${f}: ${rule}`));
    expect(found.sort()).toEqual(EXCEPTIONS.map((e) => `${e.file}: ${e.rule}`).sort());
    for (const e of EXCEPTIONS) expect(e.reason.length, e.file).toBeGreaterThan(40);
  });

  it("ships no stock control, and draws the clear button of a search field itself", () => {
    expect(files.flatMap((f) => stockControls(f, read(f)))).toEqual([]);
    const css = read("app/globals.css");
    const rule = /input\[type="search"\][^{]*::-webkit-search-cancel-button \{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(rule).toMatch(/appearance: none/);
    expect(rule).toMatch(/mask: url/);
  });

  it("catches each fault", () => {
    expect(missing('<ul role="listbox" />')).toEqual(["glide"]);
    expect(missing('const row = { role: "menu" };')).toEqual(["glide"]);
    expect(missing(`el.closest('[role="menu"]')`)).toEqual([]);
    expect(missing('// role="menu"\n<p />')).toEqual([]);
    expect(missing('useListGlide(list, open, active); <ul role="listbox" />')).toEqual([]);
    expect(missing('import { useListGlide } from "@/lib/glide"; <ul role="listbox" />')).toEqual(["glide"]);
    expect(missing('<input role="combobox" />; fetch("/api/search")')).toEqual(["searching"]);
    expect(missing('<input type="search" />; fetch("/api/search")')).toEqual(["searching"]);
    expect(missing('import { SearchSpinner } from "./Searching"; <input role="combobox" />; fetch("/x"); <SearchSpinner />; <ul aria-busy={busy} />')).toEqual([]);
    const loads = "const [pending, start] = useTransition(); start(() => router.push(href)); <form />";
    expect(missing(loads)).toEqual(["list"]);
    expect(missing(`${loads}; <ListPanel id="x" pending={pending}>`)).toEqual([]);
    expect(missing(`${loads}; <SearchingSign pending={pending} />`)).toEqual([]);
    expect(missing('<section className="list-panel" aria-busy={pending || undefined}>')).toEqual(["list"]);
    // A form that posts and loads a page is no type-ahead.
    expect(missing('<input type="search" name="q" />')).toEqual([]);
  });
});
