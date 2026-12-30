// K-1052 (decision 0920): a dashboard's figures and a map's districts are sent once for each count,
// and a figure's page is sent its own figure, not the whole panel.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { DASHBOARD_DB } from "./dashboards-setup";
import { cloudflare, counting, deploy, later, nextCache, worker } from "./k1052-harness";

vi.mock("@opennextjs/cloudflare", () => cloudflare());
vi.mock("next/cache", () => nextCache());

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;
const { dashboard, districtMap } = await import("@/lib/data/dashboards");
const { sharedRead } = await import("@/lib/cache");
const FigurePage = (await import("@/app/(public)/dashboards/figures/[id]/page")).default as unknown as (p: object) => Promise<ReactNode>;

let c: Client;
beforeAll(async () => {
  c = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${DASHBOARD_DB}` });
  await c.connect();
});
afterAll(async () => {
  await c.end();
});
beforeEach(() => {
  worker.ctx = {};
  worker.bucket.clear();
  worker.data.clear();
  later(60);
});

const open = (scope: string) => sharedRead(["dashboard", scope], (client) => dashboard(client, scope));
const openMap = (key: string) => sharedRead(["district-map", key], (client) => districtMap(client, key));
const figureReads = (statements: string[]) => statements.filter((s) => /ml\.dashboard_(type_)?figures|ml\.district_shapes/.test(s));

describe("a dashboard", () => {
  it("asks for nothing while its entry is fresh, and for no figure on the next build", async () => {
    const first = await counting(() => open("wa"));
    expect(figureReads(first.statements)).toHaveLength(1);
    expect((await counting(() => open("wa"))).statements).toEqual([]);
    deploy();
    const again = await counting(() => open("wa"));
    expect(figureReads(again.statements)).toEqual([]);
    expect(again.value).toEqual(first.value);
    expect(again.rows).toBeLessThan(first.rows / 3);
    console.log(`dashboard: ${first.rows} rows, ${first.bytes} bytes, then ${again.rows} rows, ${again.bytes} bytes`);
    worker.ctx = null;
    worker.data.clear();
    expect(await open("wa")).toEqual(first.value);
  });

  it("reads again once the job counts again", async () => {
    await open("wa");
    const { rows } = await c.query<{ id: string }>("select id from ml.dashboard_figures where scope = 'wa' and panel = 'makeup' order by ord limit 1");
    await c.query("update ml.dashboard_figures set value = 4242 where id = $1", [rows[0]!.id]);
    await c.query("update ml.dashboard_panels set computed_at = computed_at + interval '1 hour' where scope = 'wa' and panel = 'makeup'");
    deploy();
    const makeup = (await open("wa"))!.panels.find((p) => p.name === "makeup")!.panel!;
    expect(makeup.figures.find((f) => f.id === rows[0]!.id)!.value).toBe(4242);
  });

  it("shows a session's new name at once, though no count moved", async () => {
    await open("wa");
    const { rows } = await c.query<{ id: string; name: string }>(
      "select s.id, s.name from core.sessions s join ml.dashboard_panels p on p.session_id = s.id where p.scope = 'wa' limit 1",
    );
    await c.query("update core.sessions set name = 'Renamed session' where id = $1", [rows[0]!.id]);
    deploy();
    const after = (await open("wa"))!;
    await c.query("update core.sessions set name = $2 where id = $1", [rows[0]!.id, rows[0]!.name]);
    expect(after.panels.some((p) => p.panel?.sessionName === "Renamed session")).toBe(true);
  });

  it("keeps a map's districts until its panel is counted again", async () => {
    const key = (await c.query<{ k: string }>("select map_key as k from ml.district_shapes group by 1 order by count(*) desc limit 1")).rows[0]!.k;
    const first = await counting(() => openMap(key));
    expect(figureReads(first.statements).length).toBeGreaterThan(0);
    deploy();
    const again = await counting(() => openMap(key));
    expect(figureReads(again.statements)).toEqual([]);
    expect(again.value).toEqual(first.value);
    await c.query("update ml.district_shapes set name = 'Renamed' where map_key = $1", [key]);
    await c.query("update ml.dashboard_panels set computed_at = computed_at + interval '1 hour' where scope = $1", [key]);
    deploy();
    expect((await openMap(key))!.data.districts[0]!.name).toBe("Renamed");
  });
});

describe("a figure's page", () => {
  it("is sent one figure of its panel", async () => {
    const { rows } = await c.query<{ id: string; label: string; n: number }>(
      `select f.id, f.label, (select count(*)::int from ml.dashboard_figures x where x.scope = f.scope and x.panel = f.panel) as n
         from ml.dashboard_figures f where f.scope = 'wa' and f.panel = 'makeup' order by f.ord limit 1`,
    );
    const opened = await counting(async () =>
      renderToStaticMarkup(await FigurePage({ params: Promise.resolve({ id: rows[0]!.id }), searchParams: Promise.resolve({}) })),
    );
    expect(opened.value).toContain('class="source"');
    expect(opened.statements.filter((s) => s.includes("where f.scope = $1 and f.panel = any"))).toEqual([]);
  });
});
