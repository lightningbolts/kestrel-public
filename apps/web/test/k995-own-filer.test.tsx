// K-995 (decision 0885): an organization that filed only for itself in California, on rows of its own
// database (k995-own-setup.ts). The overview's table, its phone label, the CSV and the organization's
// page name filers in the place's own words.
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, expect, it, vi } from "vitest";
import { Client } from "pg";
import { OWN_DB } from "./k995-own-setup";

// The page asks who is reading, for its Follow button: here, nobody signed in (K-1225).
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined }), headers: async () => new Headers() }));

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${OWN_DB}`;
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  usePathname: () => "/lobbying",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));
let org: string;

beforeAll(async () => {
  const db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${OWN_DB}` });
  await db.connect();
  org = (await db.query("select id from core.orgs where normalized_name = 'own filer league'")).rows[0].id;
  await db.end();
});

const html = async (load: () => Promise<object>, props: object) =>
  renderToStaticMarkup((await ((await load()) as { default: (p: never) => unknown }).default(props as never)) as React.ReactElement);

it("is an organization or firm on every page that lists it", async () => {
  const overview = await html(() => import("@/app/(public)/lobbying/page"), { searchParams: Promise.resolve({ j: "ca", period: "2025" }) });
  expect(overview).toContain("Own Filer League");
  expect(overview).toContain('data-label="Organizations or firms"');
  expect(overview).toContain("Organizations or firms</th>");
  expect(overview).toContain("1 report from 1 organization or firm.");
  expect(overview.toLowerCase()).not.toMatch(/lobbyists? (or|and) firm/);

  const page = await html(() => import("@/app/(public)/lobbying/orgs/[id]/page"), { params: Promise.resolve({ id: org }), searchParams: Promise.resolve({}) });
  expect(page).toContain("Organizations and firms</h2>");
  expect(page).toContain("Organization or firm</th>");
  expect(page.toLowerCase()).not.toMatch(/lobbyists? (or|and) firm/);

  const { GET } = (await import("@/app/(public)/lobbying/csv/route")) as unknown as { GET: (r: Request) => Promise<Response> };
  const csv = await (await GET(new Request("http://k.test/lobbying/csv?j=ca&period=2025"))).text();
  // Its one report names no bill, so there is no column of bills (K-1005).
  expect(csv.split(/\r?\n/)[0]).toBe("Organization,Kestrel page,Period,Spending,Counted from,Reports,Organizations or firms");
}, 30_000);
