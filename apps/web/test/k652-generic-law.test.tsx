// K-652: the web reads its code list from core.statute_codes, so a state the loader writes appears
// on /law and on the generic /law/<abbr>/<SLUG_PREFIX>-<cite tail> pages with no web change. The
// fake state "kf" stands in for a newly loaded code; Washington and the U.S. Code keep their paths.
import type { Client } from "pg";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  permanentRedirect: (to: string) => {
    throw new Error(`permanentRedirect ${to}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/headers", () => ({ cookies: () => ({ get: () => undefined }) }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => null,
}));

import StatutesPage from "@/app/(public)/statutes/page";
import LawPage from "@/app/(public)/law/[state]/page";
import StatutePage from "@/app/(public)/law/[state]/[cite]/page";
import { CiteText } from "@/components/Statutes";
import { loadLawHub } from "@/lib/data/lawHub";
import {
  citeParam,
  codeFor,
  resolveCite,
  statuteCites,
  statuteNode,
  statutePath,
} from "@/lib/data/statutes";
import { loadCodes } from "@/lib/data/statuteCodes";
import { admin, cleanup, tag, webClient } from "./fixtures";

const t = tag();
const J = `ocd-jurisdiction/test:k652-${t}/government`;
const KF = "Zz. Code";
const CH = `${KF} ch. 1`;
const S1 = `${KF} § 1-1`;
const S2 = `${KF} § 1-2`;
let c: Client;
let web: Client;

const html = async (node: Promise<ReactNode> | ReactNode) =>
  renderToStaticMarkup(await node);
const sp = (q: Record<string, string | string[] | undefined> = {}) => ({
  searchParams: Promise.resolve(q),
});
const params = <T,>(p: T) => ({ params: Promise.resolve(p) });

beforeAll(async () => {
  c = await admin();
  web = await webClient();
  await c.query("delete from core.statute_codes where abbr = 'kf'");
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'state', 'Test State', 'kf', 'America/Denver', 'Test Legislature')`,
    [J],
  );
  await c.query(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth)
     values
       ($1, $2, 'chapter', null, '0001', 'GENERAL PROVISIONS', 'https://code.kf.test/1', 'https://code.kf.test/1', 0),
       ($1, $3, 'section', $2, '0001.0001', 'Definitions.', 'https://code.kf.test/1-1', 'https://code.kf.test/1-1', 1),
       ($1, $4, 'section', $2, '0001.0002', 'Application.', 'https://code.kf.test/1-2', 'https://code.kf.test/1-2', 1)`,
    [J, CH, S1, S2],
  );
  await c.query(
    `update core.statute_nodes set section_count = 2 where jurisdiction_id = $1 and cite = $2`,
    [J, CH],
  );
  await c.query(
    `insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256)
     values ($1, $2, 'Definitions.', 'As provided in Zz. Code § 1-2, the following terms apply.', '2026-12-01',
             'https://code.kf.test/1-1', decode('01', 'hex'))`,
    [J, S1],
  );
  await c.query(
    `insert into core.statute_references (jurisdiction_id, from_cite, to_cite, to_jurisdiction_id, kind)
     values ($1, $2, $3, $1, 'cites')`,
    [J, S1, S2],
  );
  await c.query(
    `insert into core.statute_codes
       (abbr, jurisdiction_id, name, short, prefix, source, time_zone, home_url, slug_prefix,
        section_count, loaded_at)
     values ('kf', $1, 'Test State Code', 'Zz. Code', 'Zz. Code', 'kf-code', 'America/Denver',
             'https://code.kf.test/', 'KF', 2, '2026-12-08T12:00:00Z')`,
    [J],
  );
});

afterAll(async () => {
  await c.query("delete from core.statute_codes where abbr = 'kf'");
  await c.query(
    "delete from core.statute_references where jurisdiction_id = $1",
    [J],
  );
  await c.query("delete from core.statutes where jurisdiction_id = $1", [J]);
  await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [
    J,
  ]);
  await c.query("delete from core.jurisdictions where id = $1", [J]);
  await c.end();
  await web.end();
  await cleanup(t);
});

describe("the code list comes from data", () => {
  it("loads the row the loader wrote and keeps the two built-in codes", async () => {
    await loadCodes();
    expect(codeFor("kf")?.name).toBe("Test State Code");
    expect(codeFor("kf")?.slugPrefix).toBe("KF");
    expect(codeFor("wa")?.short).toBe("RCW");
    expect(codeFor("us")?.short).toBe("U.S. Code");
    expect(codeFor("or")).toBeNull();
  });

  it("searches every code by citation and limits heading results to the selected code", async () => {
    const hub = await html(StatutesPage(sp({ q: S1 })));
    expect(hub).toContain(`href="${statutePath("kf", S1)}"`);
    const root = await html(LawPage({ ...params({ state: "kf" }), ...sp({ q: "Definitions" }) }));
    expect(root).toContain(`<span class="bill-no">${S1}</span> Definitions.`);
    const outside = await html(LawPage({ ...params({ state: "kf" }), ...sp({ q: "RCW" }) }));
    expect(outside).toContain("No matches.");
  });

  it("lists the code on /statutes with its section count and as-of time", async () => {
    const hub = await loadLawHub(web);
    expect(hub.codes.find((code) => code.abbr === "kf")).toMatchObject({
      name: "Test State Code",
      sections: 2,
      read: { adapter: "kf-code" },
    });
    const page = await html(StatutesPage());
    expect(page).toContain('href="/law/kf"');
    expect(page).toContain("Test State Code");
    expect(page).toContain("2");
  });
});

describe("the generic state path", () => {
  it("builds the same slug shape for every state code", () => {
    expect(statutePath("kf", CH)).toBe("/law/kf/KF-+Zz._Code_ch._1");
    expect(statutePath("kf", S1)).toBe("/law/kf/KF-+Zz._Code_~C2~A7_1-1");
    // Washington and the U.S. Code paths do not change.
    expect(statutePath("wa", "RCW 49.46.020")).toBe("/law/wa/RCW-49.46.020");
    expect(statutePath("us", "42 U.S.C. 1983")).toBe(
      "/law/us/42%20U.S.C.%201983",
    );
    expect(citeParam("RCW-49.46.020")).toBe("RCW 49.46.020");
  });

  it("resolves a state cite from the stored nodes, not a per-state pattern", async () => {
    await loadCodes();
    const code = codeFor("kf")!;
    expect(await resolveCite(web, code, "KF-1")).toBe(CH);
    expect(await resolveCite(web, code, "KF-1-1")).toBe(S1);
    expect(await resolveCite(web, code, "XX-1-1")).toBeNull();
    expect(await resolveCite(web, code, "KF-9-9")).toBeNull();
  });

  it("renders /law/kf and its part page through the generic path", async () => {
    const root = await html(LawPage({ ...params({ state: "kf" }), ...sp() }));
    expect(root).toContain("Test State Code");
    expect(root).toContain('href="/law/kf/KF-+Zz._Code_ch._1"');

    const part = await html(
      StatutePage({ ...params({ state: "kf", cite: "KF-+Zz._Code_ch._1" }), ...sp() }),
    );
    expect(part).toContain("General Provisions");
    expect(part).toContain('href="/law/kf/KF-+Zz._Code_~C2~A7_1-1"');
    expect(part).toContain('href="/law/kf/KF-+Zz._Code_~C2~A7_1-2"');
  });

  it("links a section's in-text cites from core.statute_references", async () => {
    await loadCodes();
    const code = codeFor("kf")!;
    const path = await statuteNode(web, code, S1);
    expect(path?.at(-1)?.cite).toBe(S1);
    const cites = await statuteCites(web, code, S1);
    expect(cites.map((row) => row.cite)).toContain(S2);
    const paragraph = renderToStaticMarkup(
      <CiteText
        text="As provided in Zz. Code § 1-2, the following terms apply."
        abbr="kf"
        cites={cites.map((row) => row.cite)}
      />,
    );
    expect(paragraph).toContain('<a href="/law/kf/KF-+Zz._Code_~C2~A7_1-2">Zz. Code § 1-2</a>');

    const section = await html(
      StatutePage({ ...params({ state: "kf", cite: "KF-+Zz._Code_~C2~A7_1-1" }), ...sp() }),
    );
    expect(section).toContain("Definitions.");
    expect(section).toContain('href="/law/kf/KF-+Zz._Code_~C2~A7_1-2"');
  });

  it("404s an abbreviation with no loaded code", async () => {
    await loadCodes();
    await expect(
      LawPage({ ...params({ state: "or" }), ...sp() }),
    ).rejects.toThrow("notFound");
  });
});
