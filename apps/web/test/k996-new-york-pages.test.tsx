// K-996 (decision 0886): the overview, an organization and a public corporation of New York, on its
// recorded reports in a database of its own (k996-state-setup.ts). One report that names six
// lobbyists is one report, its client is not one of them, and a filing shows the months it states.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { Client } from "pg";
import { NY_DB } from "./k996-state-setup";

// The page asks who is reading, for its Follow button: here, nobody signed in (K-1225).
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined }), headers: async () => new Headers() }));

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${NY_DB}`;
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  usePathname: () => "/lobbying",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));
const NY = "ocd-jurisdiction/country:us/state:ny/government";
let db: Client;

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${NY_DB}` });
  await db.connect();
});
afterAll(() => db.end());

const html = async (load: () => Promise<object>, props: object) =>
  renderToStaticMarkup((await ((await load()) as { default: (p: never) => unknown }).default(props as never)) as React.ReactElement);
const orgPage = async (name: string) => {
  const { rows } = await db.query<{ id: string }>("select distinct org_id::text as id from core.lobby_org_periods where jurisdiction_id = $1 and name ilike $2", [NY, `${name}%`]);
  expect(rows).toHaveLength(1);
  return html(() => import("@/app/(public)/lobbying/orgs/[id]/page"), { params: Promise.resolve({ id: rows[0]!.id }), searchParams: Promise.resolve({}) });
};
const text = (page: string) => page.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

it("counts a report of six lobbyists once, and its client among none of them", async () => {
  const page = await orgPage("UBER TECHNOLOGIES");
  expect(text(page)).toContain("July to December 2024");
  // Its own row stands among the filings with no lobbyist's page behind it.
  const own = page.split("<tr").filter((r) => r.includes('data-label="Filed by"') && /data-label="Filed by">(<[^>]+>)*UBER/i.test(r));
  expect(own).toHaveLength(1);
  expect(own[0]).not.toContain("/lobbying/lobbyists/");
  const { rows } = await db.query("select reports, filers from core.lobby_org_periods where jurisdiction_id = $1 and name ilike 'UBER%'", [NY]);
  expect(rows).toEqual([{ reports: 1, filers: 6 }]);
}, 30_000);

it("shows the two months a public corporation's report states", async () => {
  const page = text(await orgPage("Rochester Genesee"));
  expect(page).toContain("July to August 2024");
  expect(page).not.toContain("July to December 2024");
}, 30_000);

it("compares the months every kind of report has reached", async () => {
  // The clients' reports of 2024 run to December and the corporation's to August.
  const { rows } = await db.query<{ through: string }>(
    "select changes->>'through' as through from core.lobby_jurisdiction_periods where jurisdiction_id = $1 and period_start = '2024-01-01'",
    [NY],
  );
  expect(rows).toEqual([{ through: "2024-08-31" }]);
  const page = text(await html(() => import("@/app/(public)/lobbying/page"), { searchParams: Promise.resolve({ j: "ny", period: "2024" }) }));
  expect(page).toContain("UBER TECHNOLOGIES");
  expect(page).toContain("January to August 2024 against the same months of 2023");
}, 30_000);
