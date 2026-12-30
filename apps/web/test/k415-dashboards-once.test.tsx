// K-415 (decision 0473): the dashboards index and a district map send each table's rows once. The
// tables are client components that take the very objects the map takes, and React's RSC encoder
// sends an object it has already sent as a reference, so the rows are not sent again (before this
// they went out as the map's props and again as the server-rendered tables' RSC tree). The tests
// check that the two share objects, and count a known value in the rendered HTML.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { KestrelMap } from "@/components/map/KestrelMap";
import { LegislatureTable } from "@/components/LegislatureTables";
import { DistrictTable } from "@/components/DistrictTable";
import { DASHBOARD_DB } from "./dashboards-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;

const IndexPage = (await import("@/app/(public)/dashboards/(index)/page")).default;
const MapPage = (await import("@/app/(public)/dashboards/districts/[map]/page")).default;

type Props = Record<string, unknown>;

/** Every element of a given type in a tree, without rendering any component. */
function find(node: ReactNode, type: unknown, out: ReactElement<Props>[] = []): ReactElement<Props>[] {
  if (Array.isArray(node)) for (const n of node) find(n, type, out);
  else if (isValidElement<Props>(node)) {
    if (node.type === type) out.push(node);
    for (const v of Object.values(node.props)) if (isValidElement(v) || Array.isArray(v)) find(v as ReactNode, type, out);
  }
  return out;
}

const count = (haystack: string, needle: string) => haystack.split(needle).length - 1;

describe("the dashboards index", () => {
  it("passes the tables the same figure objects the map draws", async () => {
    const tree = await IndexPage({ searchParams: Promise.resolve({}) });
    const [map] = find(tree, KestrelMap);
    const [table] = find(tree, LegislatureTable);
    expect(map && table).toBeTruthy();
    type Row = { abbr: string; figures: object; chambers: object; sources: object; makeup: object | null };
    const states = map!.props.states as Row[];
    const rows = table!.props.rows as Row[];
    expect(states.length).toBeGreaterThan(0);
    for (const s of states) {
      const r = rows.find((x) => x.abbr === s.abbr)!;
      // The row adds two small fields; everything with figures in it is the map's own object.
      expect(r.figures).toBe(s.figures);
      expect(r.chambers).toBe(s.chambers);
      expect(r.sources).toBe(s.sources);
      expect(r.makeup).toBe(s.makeup);
    }
  });

  it("renders a figure's link once per table that shows it", async () => {
    const tree = await IndexPage({ searchParams: Promise.resolve({}) });
    const [map] = find(tree, KestrelMap);
    const state = (map!.props.states as { abbr: string; figures: Record<string, { id: string } | undefined> }[]).find((s) => s.figures.introduced);
    expect(state).toBeDefined();
    const html = renderToStaticMarkup(tree as ReactElement);
    expect(count(html, `href="/dashboards/figures/${state!.figures.introduced!.id}"`)).toBe(1);
    expect(count(html, `data-abbr="${state!.abbr}"`)).toBe(1);
    expect(count(html, `data-seats-abbr="${state!.abbr}"`)).toBe(1);
  });

  it("keeps the tables a client component", () => {
    const src = readFileSync(join(__dirname, "..", "components", "LegislatureTables.tsx"), "utf8");
    expect(src.startsWith('"use client";')).toBe(true);
  });
});

describe("a district map", () => {
  it("passes the table the same district objects the map draws, and lists each district once", async () => {
    const tree = await MapPage({ params: Promise.resolve({ map: "wa-lower" }), searchParams: Promise.resolve({}) });
    const [map] = find(tree, KestrelMap);
    const [table] = find(tree, DistrictTable);
    const district = map!.props.district as { data: { districts: { id: string }[] } };
    expect(table!.props.districts).toBe(district.data.districts);
    const html = renderToStaticMarkup(tree as ReactElement);
    const d = district.data.districts[0]!;
    expect(count(html, `data-district="${d.id}"`)).toBe(1);
    const src = readFileSync(join(__dirname, "..", "components", "DistrictTable.tsx"), "utf8");
    expect(src.startsWith('"use client";')).toBe(true);
  });
});
