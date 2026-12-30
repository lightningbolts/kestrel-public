// K-1075, in headless Chrome with the site's own stylesheet: on the workspace Dashboard, choosing a
// client or a legislature moves neither control. The K-1067 fix was checked in the source only, and
// the line of text beside the filters still pushed them to a new row on the live site.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { runDir } from "./tmp-setup";
import { DashboardFilters } from "@/components/DashboardFilters";
import { PageShell } from "@/components/PageShell";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined, refresh: () => undefined, replace: () => undefined, prefetch: () => undefined }),
  usePathname: () => "/w/olive/insights",
  useSearchParams: () => new URLSearchParams(),
}));
vi.setConfig({ testTimeout: 40_000 });

let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 60_000);
afterAll(() => browser?.close());

const FIVE = [
  { abbr: "wa", name: "Washington" },
  { abbr: "dc", name: "District of Columbia" },
  { abbr: "mp", name: "Commonwealth of the Northern Mariana Islands" },
  { abbr: "ut", name: "Utah" },
  { abbr: "us", name: "Congress" },
];
const TWO = [{ id: "a", name: "Test client A" }, { id: "b", name: "Test client B" }];
const FOUR = [...TWO, { id: "c", name: "The Northwest Association of Independent Community Pharmacies" }, { id: "d", name: "D" }];
type Props = Pick<Parameters<typeof DashboardFilters>[0], "client" | "legislature" | "legislatures" | "billCount">;
/** What the reader sees after each choice: a longer line of text, fewer legislatures, a longer name. */
const CHOICES: Props[] = [
  { client: null, legislature: null, legislatures: FIVE, billCount: 32 },
  { client: "a", legislature: null, legislatures: [FIVE[0]!], billCount: 1 },
  { client: "b", legislature: null, legislatures: FIVE.slice(0, 3), billCount: 1234 },
  { client: "a", legislature: "mp", legislatures: FIVE, billCount: 2 },
  { client: null, legislature: "ut", legislatures: FIVE, billCount: 0 },
];
const css = siteCss();

async function places(props: Props, clients: typeof TWO, width: number) {
  const page = renderToStaticMarkup(
    <PageShell
      crumbs="Olive / Dashboard"
      title="Dashboard"
      below={<DashboardFilters action="/w/olive/insights" clients={clients} clientHref={(id) => `?client=${id}`} updatedAt="2026-12-25T23:03:00Z" {...props} />}
    />,
  );
  const file = join(mkdtempSync(join(runDir(), "k1075-")), "page.html");
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body><header class="ws-bar"></header><div class="ws"><nav class="tree"></nav><div class="view">${page}</div></div></body></html>`);
  await browser.open(pathToFileURL(file).href, { width, theme: "dark" });
  return browser.evaluate<Record<string, number[]>>(`(() => { const at = (e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map((n) => Math.round(n * 10) / 10); };
    const out = { legislature: at(document.querySelector("[data-legislature-filter] .sel > button")) };
    [...document.querySelectorAll("[data-client-filter] :is(.seg > a, .sel > button)")].forEach((e, i) => { out["client " + i] = at(e); });
    out.wide = [document.documentElement.scrollWidth <= innerWidth ? 0 : document.documentElement.scrollWidth];
    return out; })()`);
}

it.each([
  [1440, TWO], [1240, TWO], [1024, TWO], [768, TWO], [375, TWO],
  [1440, FOUR], [1024, FOUR], [375, FOUR],
] as const)("no choice moves or resizes either filter at %i px", async (width, clients) => {
  const first = await places(CHOICES[0]!, [...clients], width);
  expect(Object.keys(first).length).toBe(clients.length > 2 ? 3 : 5);
  expect(first.wide).toEqual([0]);
  for (const choice of CHOICES.slice(1)) expect(await places(choice, [...clients], width), JSON.stringify(choice)).toEqual(first);
});
