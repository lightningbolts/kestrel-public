// K-562: the law explorer's views. The layouts are pure and the views render on the server, so
// this file checks them without a browser; the workspace overlay is read through the app's own
// workspace helpers and RLS, with rows made as the superuser only where production writes them.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { LawIcicle, LawTreemap, ShadeLegend, StatuteOutline, StatuteViewSwitch } from "@/components/LawViews";
import {
  StatuteWeb,
  WEB_LABEL_CHARS,
  radialLayout,
  webLabels,
} from "@/components/StatuteWeb";
import {
  CODES,
  citeParamFor,
  statuteBills,
  statuteChildren,
  statuteCitedBy,
  statuteCites,
  statuteNode,
  statuteReferenceEdges,
  statuteSessions,
  statuteSubtree,
  type ChildNode,
  type SubTreeNode,
} from "@/lib/data/statutes";
import { lawOverlay, lawWorkspace } from "@/lib/data/statuteOverlay";
import { SITEMAP_PATHS } from "@/lib/site";
import {
  blockValue,
  capWebTree,
  icicleBands,
  lawMineHref,
  lawViewHref,
  parseStatuteView,
  pickStatuteSession,
  shadeBin,
  shadeTotal,
  squarify,
  WEB_NODE_CAP,
  type WebNode,
} from "@/lib/statutes/views";
import { admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";

const NODE = (cite: string, level: ChildNode["level"], sectionCount: number, bills: number, heading: string | null = null): ChildNode => ({
  cite,
  level,
  parentCite: null,
  heading,
  officialUrl: "https://example.test",
  removed: false,
  depth: level === "section" ? 2 : level === "chapter" ? 1 : 0,
  sectionCount,
  children: 0,
  bills,
  activityAt: new Date("2026-12-05T12:00:00Z"),
});

describe("tree map layout", () => {
  it("fills the box and keeps the input order", () => {
    const items = [
      { key: "a", value: 6 },
      { key: "b", value: 3 },
      { key: "c", value: 1 },
    ];
    const rects = squarify(items, 100, 60);
    expect(rects.map((r) => r.key)).toEqual(["a", "b", "c"]);
    const area = rects.reduce((sum, r) => sum + r.width * r.height, 0);
    expect(area).toBeCloseTo(6000, 6);
    expect(rects.every((r) => r.x >= 0 && r.y >= 0 && r.x + r.width <= 100.0001 && r.y + r.height <= 60.0001)).toBe(true);
    expect(squarify(items, 100, 60)).toEqual(rects);
  });

  it("draws nothing for an empty or zero tree", () => {
    expect(squarify([], 100, 60)).toEqual([]);
    expect(squarify([{ key: "a", value: 0 }], 100, 60)).toEqual([]);
  });

  it("falls back to the number of children while section counts are zero, never to zero", () => {
    expect(blockValue({ level: "chapter", sectionCount: 0, children: 4 }, true)).toBe(4);
    expect(blockValue({ level: "chapter", sectionCount: 0, children: 0 }, true)).toBe(1);
    expect(blockValue({ level: "chapter", sectionCount: 7, children: 4 })).toBe(7);
    expect(blockValue({ level: "section", sectionCount: 0, children: 0 }, true)).toBe(1);
  });

  it("places an icicle's children inside their parent's band", () => {
    const bands = icicleBands(
      [
        { key: "t1", parent: null, value: 4 },
        { key: "t2", parent: null, value: 2 },
        { key: "c1", parent: "t1", value: 3 },
        { key: "c2", parent: "t1", value: 1 },
      ],
      600,
      2,
      null,
    );
    const t1 = bands.find((b) => b.key === "t1")!;
    const c1 = bands.find((b) => b.key === "c1")!;
    expect(t1.x0).toBe(0);
    expect(t1.x1).toBeCloseTo(400, 6);
    expect(c1.x0).toBeCloseTo(t1.x0, 6);
    expect(c1.x1).toBeCloseTo(300, 6);
  });
});

describe("view addresses and the legend", () => {
  it("keeps ?view= and ?mine= on every address, and reads an unknown view as the tree map", () => {
    expect(parseStatuteView("icicle")).toBe("icicle");
    expect(parseStatuteView("nope")).toBe("treemap");
    expect(parseStatuteView(undefined)).toBe("treemap");
    expect(lawViewHref("wa", "RCW 49", "web")).toBe("/law/wa/RCW-49?view=web");
    expect(lawViewHref("wa", "RCW 49", "icicle", true)).toBe("/law/wa/RCW-49?view=icicle&mine=1");
    expect(lawMineHref("wa", "RCW 49", "icicle", true)).toBe("/law/wa/RCW-49?view=icicle");
    expect(lawMineHref("wa", null, "treemap", false)).toBe("/law/wa?view=treemap&mine=1");
    expect(lawViewHref("wa", "RCW 49", "web", false, "2025-2026")).toBe(
      "/law/wa/RCW-49?view=web&session=2025-2026",
    );
    expect(lawViewHref("wa", "RCW 49", "icicle", true, "2025-2026")).toBe(
      "/law/wa/RCW-49?view=icicle&mine=1&session=2025-2026",
    );
    expect(lawMineHref("wa", null, "treemap", true, "2025-2026")).toBe(
      "/law/wa?view=treemap&session=2025-2026",
    );
    expect(SITEMAP_PATHS).toContain("/law/us");
  });

  it("picks the newest session with activity, not December's prefiled biennium", () => {
    const sessions = [
      {
        id: "new",
        identifier: "2027-2028",
        name: "2027-28 Regular Session",
        startDate: "2027-01-11",
        activity: false,
        newest: true,
      },
      {
        id: "old",
        identifier: "2025-2026",
        name: "2025-26 Regular Session",
        startDate: "2025-01-13",
        activity: true,
        newest: false,
      },
    ];
    expect(pickStatuteSession(sessions, null)?.identifier).toBe("2025-2026");
    expect(pickStatuteSession(sessions, "2027-2028")?.identifier).toBe("2027-2028");
    expect(pickStatuteSession([sessions[0]!], null)?.identifier).toBe("2027-2028");
  });

  it("reads a U.S. Code cite from the address and keeps it in the path", () => {
    expect(citeParamFor("us", "42%20U.S.C.%201983")).toBe("42 U.S.C. 1983");
    expect(citeParamFor("us", "1%20U.S.C.%20ch.%201")).toBe("1 U.S.C. ch. 1");
    expect(citeParamFor("us", "1%20U.S.C.%20subtitle%20I")).toBe("1 U.S.C. subtitle I");
    expect(citeParamFor("us", "1%20U.S.C.")).toBe("1 U.S.C.");
    expect(citeParamFor("us", "42%20U.S.C.%201983;drop")).toBeNull();
    expect(lawViewHref("us", "42 U.S.C. 1983", "outline")).toBe("/law/us/42%20U.S.C.%201983?view=outline");
  });

  it("marks the current segment and links the other three", () => {
    const html = renderToStaticMarkup(<StatuteViewSwitch abbr="wa" cite="RCW 49" view="icicle" mine />);
    expect(html).toContain('href="/law/wa/RCW-49?view=treemap&amp;mine=1"');
    expect(html).toContain('href="/law/wa/RCW-49?view=outline&amp;mine=1"');
    expect(html).toContain('href="/law/wa/RCW-49?view=web&amp;mine=1"');
    expect(html).toContain("icicle");
    expect(html).toContain('aria-current="page"');
  });

  it("names every shading bin's range and its count", () => {
    expect(shadeBin(0)).toBe(0);
    expect(shadeBin(1)).toBe(1);
    expect(shadeBin(3)).toBe(2);
    expect(shadeBin(4)).toBe(3);
    expect(shadeBin(8)).toBe(4);
    const html = renderToStaticMarkup(<ShadeLegend nodes={[NODE("a", "title", 4, 1), NODE("b", "title", 2, 8)]} />);
    expect(html).toContain("1 bill");
    expect(html).toContain("8 or more bills");
    expect(html).toContain("data-law-legend");
    expect(html).toContain('href="#bills"');
  });

  it("draws the map in one neutral fill with the bills table and no legend under 20 bills", () => {
    const nodes = [NODE("a", "title", 10, 2), NODE("b", "title", 6, 1)];
    expect(shadeTotal(nodes)).toBe(3);
    const html = renderToStaticMarkup(<LawTreemap abbr="wa" view="treemap" nodes={nodes} />);
    expect(html).toContain("data-law-chart");
    expect(html).toContain("law-treemap-svg");
    expect(html).toContain("data-law-table");
    expect(html).toContain("Fewer than 20 bills");
    expect(html).not.toContain("data-law-legend");
    expect(html).toContain("law-shade-0");
    for (const shade of ["law-shade-1", "law-shade-2", "law-shade-3", "law-shade-4"]) {
      expect(html).not.toContain(shade);
    }
  });

  it("draws the shaded map and the stepped legend when at least 20 bills are behind it", () => {
    const nodes = [NODE("a", "title", 10, 12), NODE("b", "title", 6, 9)];
    const html = renderToStaticMarkup(<LawTreemap abbr="wa" view="treemap" nodes={nodes} />);
    expect(html).toContain("data-law-chart");
    expect(html).toContain("law-treemap-svg");
    expect(html).toContain("data-law-legend");
    expect(html).toContain("law-shade-4");
    expect(html).not.toContain("data-law-table");
  });

  it("draws the icicle in one neutral fill with the table under 20 bills", () => {
    const roots = [NODE("a", "title", 10, 2), NODE("b", "title", 6, 1)];
    const html = renderToStaticMarkup(
      <LawIcicle abbr="wa" cite={null} view="icicle" roots={roots} subtree={[]} capped={false} />,
    );
    expect(html).toContain("data-law-chart");
    expect(html).toContain("law-icicle-svg");
    expect(html).toContain("data-law-table");
    expect(html).not.toContain("data-law-legend");
    expect(html).toContain("law-shade-0");
  });

  it("sizes by children and says so while section counts are still zero", () => {
    const nodes = [
      { ...NODE("a", "title", 0, 1, "AN ACT ABOUT WATER"), children: 3 },
      { ...NODE("b", "title", 0, 1, "AN ACT ABOUT SCHOOLS"), children: 1 },
    ];
    const html = renderToStaticMarkup(<LawTreemap abbr="wa" view="treemap" nodes={nodes} />);
    expect(html).toContain("Sizes count chapters until section counts are computed.");
    expect(html).toContain("data-law-chart");
  });
});

describe("outline and web", () => {
  const roots = [NODE("RCW 49", "title", 2, 1, "LABOR REGULATIONS")];
  const subtree: SubTreeNode[] = [
    { ...NODE("RCW 49.46", "chapter", 2, 1, "MINIMUM WAGE"), parentCite: "RCW 49", distance: 0 },
    { ...NODE("RCW 49.46.020", "section", 0, 1, "Minimum hourly wage."), parentCite: "RCW 49.46", distance: 1 },
  ];

  it("renders the collapsible outline with scripts off", () => {
    const html = renderToStaticMarkup(
      <StatuteOutline abbr="wa" view="outline" roots={roots} subtree={subtree} capped={false} />,
    );
    expect(html).toContain("<details>");
    // K-604: the outline shows the stored all-caps heading in title case.
    expect(html).toContain("Labor Regulations");
    expect(html).not.toContain("LABOR REGULATIONS");
    expect(html).toContain("2 sections");
    expect(html).toContain("1 bill");
    expect(html).toContain('href="/law/wa/RCW-49.46?view=outline"');
  });

  it("shows the outline before the web layout runs, so scripts off still read it", () => {
    const html = renderToStaticMarkup(
      <StatuteWeb
        roots={[]}
        kids={{}}
        edges={[]}
        bills={[]}
        billTotal={0}
        outlineHref="/law/wa?view=outline"
        fallback={<p>Outline fallback</p>}
      />,
    );
    expect(html).toContain("Outline fallback");
    expect(html).not.toContain("data-law-web");
  });

  it("places 46 radial labels outside the circle without overlap and cuts them to 24 characters", () => {
    const nodes: WebNode[] = Array.from({ length: 46 }, (_, i) => ({
      cite: `RCW ${i + 1}`,
      level: "title",
      parent: null,
      heading: `Title ${i + 1} with a long heading that would pile up on its neighbours`,
      sectionCount: 1,
      bills: 0,
      href: `/law/wa/RCW-${i + 1}`,
    }));
    const positions = radialLayout(nodes, {}, new Set());
    const labels = webLabels(nodes, positions);
    expect(labels).toHaveLength(46);
    expect(labels.every((label) => label.text.length <= WEB_LABEL_CHARS)).toBe(true);
    // Dense means the cite alone, not the long heading.
    expect(labels.every((label) => !label.text.includes("Title"))).toBe(true);

    // The bounding box of each label is the box of its text in its own rotated frame: one line
    // high, its text wide, and anchored where the label sits. Two boxes overlap only when the
    // rotated boxes themselves do, not when their loose upright rectangles happen to cross.
    type Point = { x: number; y: number };
    const charWidth = 7;
    const lineHeight = 14;
    const boxes: Point[][] = labels.map((label) => {
      const width = label.text.length * charWidth;
      const corners =
        label.anchor === "start"
          ? [
              [0, -lineHeight / 2],
              [width, -lineHeight / 2],
              [width, lineHeight / 2],
              [0, lineHeight / 2],
            ]
          : [
              [-width, -lineHeight / 2],
              [0, -lineHeight / 2],
              [0, lineHeight / 2],
              [-width, lineHeight / 2],
            ];
      const radians = (label.rotation * Math.PI) / 180;
      const cos = Math.cos(radians);
      const sin = Math.sin(radians);
      return corners.map(([x, y]) => ({
        x: label.x + x! * cos - y! * sin,
        y: label.y + x! * sin + y! * cos,
      }));
    });
    const dot = (p: Point, axis: Point) => p.x * axis.x + p.y * axis.y;
    const project = (box: Point[], axis: Point) => {
      const values = box.map((p) => dot(p, axis));
      return [Math.min(...values), Math.max(...values)] as const;
    };
    const boxesOverlap = (a: Point[], b: Point[]) => {
      const edges = [
        ...a.map((p, i) => [p, a[(i + 1) % a.length]!] as const),
        ...b.map((p, i) => [p, b[(i + 1) % b.length]!] as const),
      ];
      for (const [p, q] of edges) {
        const axis = { x: -(q.y - p.y), y: q.x - p.x };
        const [aMin, aMax] = project(a, axis);
        const [bMin, bMax] = project(b, axis);
        if (aMax <= bMin || bMax <= aMin) return false;
      }
      return true;
    };
    for (let i = 0; i < boxes.length; i++) {
      for (let j = i + 1; j < boxes.length; j++) {
        expect(boxesOverlap(boxes[i]!, boxes[j]!)).toBe(false);
      }
    }
  });

  it("caps the web view at 300 nodes and says when it did", () => {
    const roots: WebNode[] = [];
    const kids: Record<string, WebNode[]> = {};
    for (let i = 0; i < 5; i++) {
      roots.push({
        cite: `root-${i}`,
        level: "title",
        parent: null,
        heading: `Root ${i}`,
        sectionCount: 100,
        bills: 1,
        href: `/law/wa/${i}`,
      });
      kids[`root-${i}`] = Array.from({ length: 100 }, (_, j) => ({
        cite: `child-${i}-${j}`,
        level: "chapter" as const,
        parent: `root-${i}`,
        heading: `Child ${i}.${j}`,
        sectionCount: 1,
        bills: 0,
        href: `/law/wa/${i}.${j}`,
      }));
    }
    const capped = capWebTree(roots, kids, roots.map((r) => r.cite), WEB_NODE_CAP);
    expect(capped.nodes).toHaveLength(WEB_NODE_CAP);
    expect(capped.capped).toBe(true);
  });
});

describe("the law reads and the workspace overlay", () => {
  const t = tag();
  let core: Core;
  let code: (typeof CODES)[string];
  let c: Client;
  let web: Client;
  let sessionId: string;
  let userId: string;
  let otherId: string;
  let workspaceId: string;
  let slug: string;

  beforeAll(async () => {
    core = await makeCore(t);
    code = { ...CODES.wa!, jurisdictionId: core.jurisdictionId };
    c = await admin();
    web = await webClient();
    const j = core.jurisdictionId;
    const session = await c.query<{ id: string }>(
      "select id from core.sessions where jurisdiction_id = $1 order by start_date desc limit 1",
      [j],
    );
    sessionId = session.rows[0]!.id;
    // A newer biennium with only prefiled bills: no statute_activity rows yet.
    await c.query(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2029-2030', '2029-30 session', 'biennium', true, '2029-01-08')`,
      [j],
    );
    await c.query(
      `insert into core.statute_nodes
         (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth, section_count)
       values
         ($1, 'RCW 49', 'title', null, '0049', 'LABOR REGULATIONS', 'https://x.test/49', 'https://x.test/49', 0, 2),
         ($1, 'RCW 49.46', 'chapter', 'RCW 49', '0049.46', 'MINIMUM WAGE', 'https://x.test/49.46', 'https://x.test/49.46', 1, 2),
         ($1, 'RCW 49.46.010', 'section', 'RCW 49.46', '0049.46.010', 'Definitions.', 'https://x.test/010', 'https://x.test/010', 2, 0),
         ($1, 'RCW 49.46.020', 'section', 'RCW 49.46', '0049.46.020', 'Minimum hourly wage.', 'https://x.test/020', 'https://x.test/020', 2, 0)`,
      [j],
    );
    const sec = await c.query<{ id: string }>(
      `insert into core.bill_version_sections
         (version_id, ordinal, heading, amends_cite, change_kind, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', 'RCW 49.46.020', 'amend', 'Sec. 1. RCW 49.46.020 is amended.', 0, 40)
       returning id`,
      [core.versionId],
    );
    await c.query(
      `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id)
       values ($1, 'RCW 49.46.020', 'amends', $2, $3, $4)`,
      [j, core.bills[0]!.id, core.versionId, sec.rows[0]!.id],
    );
    await c.query(
      `insert into core.statute_activity (jurisdiction_id, cite, session_id, bills, sections, computed_at)
       values ($1, 'RCW 49', $2, 1, 1, '2026-12-05T12:00:00Z'),
              ($1, 'RCW 49.46', $2, 1, 1, '2026-12-05T12:00:00Z'),
              ($1, 'RCW 49.46.010', $2, 0, 0, '2026-12-05T12:00:00Z'),
              ($1, 'RCW 49.46.020', $2, 1, 1, '2026-12-05T12:00:00Z')`,
      [j, sessionId],
    );
    // The code page's bills, as the loader writes them with the activity (K-694).
    await c.query(
      `insert into core.statute_code_bills (jurisdiction_id, bill_id, session_id)
       select $1, b.id, b.session_id from core.bills b where b.id = $2`,
      [j, core.bills[0]!.id],
    );
    await c.query(
      `insert into core.statute_references (jurisdiction_id, from_cite, to_cite, to_jurisdiction_id, kind)
       values ($1, 'RCW 49.46.020', 'RCW 49.46.010', $1, 'cites')`,
      [j],
    );
    const user = await makeUser(t, "Alice");
    userId = user.id;
    otherId = (await makeUser(t, "Bob")).id;
    slug = `law-${t}`;
    workspaceId = await makeWorkspace(userId, slug, "Law workspace");
    await inWorkspace(userId, slug, async (tx) => {
      const list = await tx.client.query<{ id: string }>(
        "insert into app.watchlists (workspace_id, name, created_by) values ($1, 'Tracked', $2) returning id",
        [tx.ws.id, userId],
      );
      await tx.client.query(
        "insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, added_by) values ($1, $2, $3, $4)",
        [tx.ws.id, list.rows[0]!.id, core.bills[0]!.id, userId],
      );
      await tx.client.query(
        "insert into app.positions (workspace_id, bill_id, grade, tags, set_by) values ($1, $2, 'support', '{}', $3)",
        [tx.ws.id, core.bills[0]!.id, userId],
      );
    });
  });

  afterAll(async () => {
    const j = core.jurisdictionId;
    await c.query("delete from core.statute_references where jurisdiction_id = $1", [j]);
    await c.query("delete from core.statute_activity where jurisdiction_id = $1", [j]);
    await c.query("delete from core.statute_code_bills where jurisdiction_id = $1", [j]);
    await c.query("delete from core.statute_bill_links where jurisdiction_id = $1", [j]);
    await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [j]);
    await c.end();
    await web.end();
    await cleanup(t);
  });

  it("reads children and the subtree from the precomputed activity", async () => {
    const titles = await statuteChildren(web, code, null, sessionId);
    expect(titles.map((n) => [n.cite, n.sectionCount, n.bills])).toEqual([["RCW 49", 2, 1]]);
    const chapter = (await statuteNode(web, code, "RCW 49.46"))!.at(-1)!;
    const sections = await statuteChildren(web, code, chapter, sessionId);
    expect(sections.map((n) => [n.cite, n.bills])).toEqual([
      ["RCW 49.46.010", 0],
      ["RCW 49.46.020", 1],
    ]);
    const subtree = await statuteSubtree(web, code, null, 3, sessionId, 100);
    expect(subtree.capped).toBe(false);
    expect(subtree.rows.map((n) => [n.cite, n.distance, n.bills])).toEqual([
      ["RCW 49", 0, 1],
      ["RCW 49.46", 1, 1],
      ["RCW 49.46.010", 2, 0],
      ["RCW 49.46.020", 2, 1],
    ]);
  });

  it("offers the sessions with activity plus the newest, and skips the empty newest by default", async () => {
    const rows = await statuteSessions(web, code);
    expect(rows.map((row) => [row.identifier, row.activity, row.newest])).toEqual([
      ["2029-2030", false, true],
      ["2027-2028", true, false],
    ]);
    expect(pickStatuteSession(rows, null)?.identifier).toBe("2027-2028");
    expect(pickStatuteSession(rows, "2029-2030")?.identifier).toBe("2029-2030");
  });

  it("reads the session's bills, the cross-references, and the cites in both directions", async () => {
    const section = (await statuteNode(web, code, "RCW 49.46.020"))!.at(-1)!;
    const bills = await statuteBills(web, code, section, 10, sessionId);
    expect(bills.total).toBe(1);
    expect(bills.rows[0]!.cites).toEqual(["RCW 49.46.020"]);
    const wholeCode = await statuteBills(web, code, null, 10, sessionId);
    expect(wholeCode.total).toBe(1);
    expect(wholeCode.rows.map((b) => b.identifier)).toEqual(["HB 1"]);
    const chapter = (await statuteNode(web, code, "RCW 49.46"))!.at(-1)!;
    const edges = await statuteReferenceEdges(web, code, chapter, 10);
    expect(edges).toEqual([{ from: "RCW 49.46.020", to: "RCW 49.46.010", count: 1 }]);
    expect((await statuteCites(web, code, "RCW 49.46.020")).map((n) => n.cite)).toEqual(["RCW 49.46.010"]);
    const citedBy = await statuteCitedBy(web, code, "RCW 49.46.010");
    expect(citedBy.total).toBe(1);
    expect(citedBy.rows.map((n) => n.cite)).toEqual(["RCW 49.46.020"]);
  });

  it("finds the reader's workspace, and reads the tracked bills and their position through it", async () => {
    expect(await lawWorkspace(userId, null)).toEqual({ slug, name: "Law workspace" });
    expect(await lawWorkspace(otherId, null)).toBeNull();
    const overlay = await lawOverlay(userId, slug, code, ["RCW 49", "RCW 49.46", "RCW 49.46.020"], sessionId);
    expect(overlay.nodes["RCW 49"]).toMatchObject({ bills: 1, support: 1, oppose: 0, none: 0, side: "support" });
    expect(overlay.nodes["RCW 49.46.020"]).toMatchObject({ bills: 1, side: "support" });
    expect(overlay.totalBills).toBe(1);
    expect(overlay.workspace).toEqual({ slug, name: "Law workspace" });
    expect(workspaceId).toBeTruthy();
  });
});
