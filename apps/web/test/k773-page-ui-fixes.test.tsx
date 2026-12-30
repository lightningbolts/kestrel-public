// K-773: the account page's usage table reads compactly and stacks on a phone, the workspace phone
// header's folders button is Search's box, the folders panel's Close takes the panel's width, and one
// row of controls shares one height (owner, 2026-12-11; decisions 0447, 0526, and 0747).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { UsageTable } from "@/components/ai/account/UsageTable";
import { USAGE_PAGE, type UsageRow } from "@/lib/ai/server/store";
import { formatDateTime } from "@/lib/format";
import { declsFor, tokenAt } from "./k434-css";
import { siteCss } from "./k377-css";

const WEB = join(__dirname, "..");
const read = (p: string) => readFileSync(join(WEB, p), "utf8");
const aiCss = read("app/account/ai/ai.css");

/** This year in the logs' zone, so a fixed December row never reads with a year a test did not expect. */
const YEAR = new Intl.DateTimeFormat("en-US", { timeZone: "America/Los_Angeles", year: "numeric" }).format(new Date());
const AT = `${YEAR}-12-08T19:44:00.000Z`;

const row = (i: number, over: Partial<UsageRow> = {}): UsageRow => ({
  id: `00000000-0000-4000-8000-00000000000${i}`,
  outputId: null,
  provider: "openai",
  model: "gpt-5-mini-2026-08-07",
  task: "summary",
  status: "done",
  errorKind: null,
  msTotal: 4210,
  inputTokens: 12031,
  outputTokens: 180,
  createdAt: AT,
  subjectId: null,
  ...over,
});

const table = (rows: UsageRow[]) => renderToStaticMarkup(<UsageTable rows={rows} next={null} paged={false} />);

describe("the usage table is compact", () => {
  it("puts the provider and its model in one cell, in the body face, and drops the Model column", () => {
    const html = table([row(1, { provider: "on_device", model: "chrome-built-in" })]);
    expect(html).toContain('<td data-label="Provider">On-device model<div class="ai-model">chrome-built-in</div></td>');
    expect(html).not.toContain(">Model<");
    // A long provider-qualified id stays whole in the cell.
    const long = table([row(2, { model: "anthropic/claude-sonnet-4-5" })]);
    // A model id may break only after its "/", never inside a name.
    expect(long).toContain('<div class="ai-model">anthropic/<wbr/>claude-sonnet-4-5</div>');
  });

  it("labels every cell for the stacked phone layout", () => {
    const html = table([row(1), row(2)]);
    const cells = html.match(/<td/g)?.length ?? 0;
    const labelled = html.match(/<td[^>]*data-label=/g)?.length ?? 0;
    expect(cells).toBeGreaterThan(0);
    expect(labelled).toBe(cells);
  });

  it("shows a short date and keeps the full date, time, and zone in the title", () => {
    const html = table([row(1)]);
    const full = formatDateTime(AT, "America/Los_Angeles");
    expect(html).toContain(`<time dateTime="${AT}" title="${full}">Dec 8, 11:44 AM</time>`);
    expect(full).toContain("PST");
  });

  it("shows 25 rows a page", () => {
    expect(USAGE_PAGE).toBe(25);
  });
});

describe("the usage table's stylesheet", () => {
  it("draws the model id in the body face and never breaks a word", () => {
    const d = declsFor(".ai-usage .ai-model", { width: 1440 }, aiCss);
    expect(d.get("font-family")).toBeUndefined();
    expect(declsFor(".ai-usage td", { width: 1440 }, aiCss).get("word-break")).toBe("normal");
    expect(d.get("white-space")).toBe("nowrap");
    expect(aiCss).not.toMatch(/\.ai-model[^{]*\{[^}]*var\(--mono\)/);
    expect(aiCss).not.toMatch(/overflow-wrap:\s*anywhere/);
    expect(declsFor(".ai-usage th", { width: 1440 }, aiCss).get("white-space")).toBe("nowrap");
  });

  it("stacks a row under its date on a phone, with each cell named by data-label", () => {
    const at = (sel: string) => declsFor(sel, { width: 375 }, aiCss);
    expect(at(".ai-usage tr").get("display")).toBe("block");
    // Above .ac-flat .t td in specificity, so the flat table's padding and rules give way.
    expect(at(".ac-flat .t.ai-usage td").get("display")).toBe("block");
    expect(at(".ac-flat .t.ai-usage td").get("border")).toBe("0");
    expect(at(".ai-usage thead").get("position")).toBe("absolute");
    expect(at('.ai-usage td[data-label]:not([data-label=""])::before').get("content")).toContain("attr(data-label)");
    // The scroll wrapper steps aside at this width and only this width.
    expect(at(".ac-flat.scroll-x").get("overflow-x")).toBe("visible");
    expect(declsFor(".ac-flat.scroll-x", { width: 1440 }, aiCss).get("overflow-x")).toBeUndefined();
  });
});

describe("the workspace phone header's folders button", () => {
  it("is Search's 44 px box, centered, with the same rim and radius", () => {
    const css = siteCss();
    const d = declsFor(".ws-bar > .tree-open", { width: 640 }, css);
    const height = d.get("height");
    expect(height === "44px" || height === "var(--control-h)").toBe(true);
    expect(tokenAt("--control-h", { width: 640 }, css)).toBe("44px");
    expect(d.get("width")).toBe("44px");
    expect(d.get("align-self")).toBe("center");
    expect(d.get("border")).toBe(declsFor(".ws-bar .search-btn", { width: 640 }, css).get("border"));
    expect(d.get("border-radius")).toBe(declsFor(".ws-bar .search-btn", { width: 640 }, css).get("border-radius"));
    expect(d.get("background")).toBe(declsFor(".ws-bar .search-btn", { width: 640 }, css).get("background"));
    // A 320 px phone narrows both controls to 40 px, and the height holds.
    expect(declsFor(".ws-bar > .tree-open", { width: 320 }, css).get("width")).toBe("40px");
    expect(declsFor(".ws-bar > .tree-open", { width: 320 }, css).get("height")).toBe("var(--control-h)");
  });
});

describe("the folders panel's Close button", () => {
  it("takes the panel's width and is not the small size", () => {
    expect(declsFor(".tree-close .btn", { width: 375 }, siteCss()).get("width")).toBe("100%");
    const frame = read("components/WorkspaceFrame.tsx");
    expect(frame).toContain('<button type="button" className="btn" onClick={close}>');
    expect(frame).not.toContain('<button type="button" className="btn small" onClick={close}>');
  });
});

describe("one row of controls shares one height", () => {
  it("draws the workspace bill page's Track this bill at the full size beside Public page", () => {
    const page = read("app/w/[ws]/bills/[id]/page.tsx");
    expect(page).toContain("<TrackButton billId={id}");
    expect(page).not.toContain("<TrackButton small billId={id}");
  });

  it("keeps a table row's own actions small, as the spec says", () => {
    // The audit found no other mixed row. The Track in a bill list stays the small row action.
    expect(read("app/(public)/bills/(index)/page.tsx")).toMatch(/<TrackButton\s+small/);
    expect(read("app/w/[ws]/people/page.tsx")).toContain('<SubmitButton className="btn small" aria-label={`Unfollow ${p.name}`}>');
  });
});
