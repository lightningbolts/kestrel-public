// K-323 (decision 0396): no dead /#votes link, a bad escape in the sign-in return path, state
// codes that are own keys, bill addresses checked before any read, a title on every public page,
// member score links to filters that exist, one Congress name, and the member name suffix. No
// database: the bill route test fails if anything asks for a connection.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { describe, expect, it, vi } from "vitest";

// Any database read in this file is a failure: the bill route check must answer first.
const dbCalls = vi.hoisted(() => ({ count: 0 }));
vi.mock("@/lib/cache", async (orig) => {
  const real = await orig<typeof import("@/lib/cache")>();
  return {
    ...real,
    sharedRead: async () => {
      dbCalls.count++;
      throw new Error("no database in this test");
    },
  };
});
vi.mock("@/lib/db", async (orig) => {
  const real = await orig<typeof import("@/lib/db")>();
  const refuse = () => {
    dbCalls.count++;
    throw new Error("no database in this test");
  };
  return { ...real, newClient: refuse, asUser: refuse, readPublic: refuse, inWorkspace: refuse };
});
vi.mock("@/lib/auth", () => ({ requestAuthClient: async () => null, currentUserId: async () => null }));
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => undefined, getAll: () => [] }),
  headers: async () => new Headers(),
}));

import { NextRequest } from "next/server";
import { GET as authCallback } from "@/app/auth/callback/route";
import { FOOTER_COLUMNS } from "@/components/SiteFooter";
import { interpretKey } from "@/lib/keys";
import { isStateCode } from "@/lib/fips";
import { decodeNext } from "@/lib/supabase";
import { isBillRoute } from "@/lib/billRoute";
import { parseBillSlug } from "@/lib/data/public";
import { loadBill, billTermRedirect } from "@/lib/data/pageLoads";
import { PUBLIC_ROUTES } from "@/lib/route";
import { SCORE_FILTERS, VOTE_FILTERS } from "@/lib/data/voteRecord";
import { congressName, legislatureName } from "@/lib/congress";
import { legislatureLabel } from "@/lib/data/bill-filters";
import { suffixDistrict } from "@/lib/chambers";
import { partySuffix } from "@/lib/party";

const WEB = join(__dirname, "..");
const APP = join(WEB, "app");

/** Every .ts and .tsx file under a directory, tests excluded. */
function sources(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) out.push(...sources(full));
    else if (/\.tsx?$/.test(name)) out.push(full);
  }
  return out;
}

describe("no dead votes anchor", () => {
  it("no source file links to /#votes", () => {
    const hits = ["app", "components", "lib"]
      .flatMap((d) => sources(join(WEB, d)))
      .filter((f) => readFileSync(f, "utf8").includes("/#votes"))
      .map((f) => relative(WEB, f));
    expect(hits).toEqual([]);
  });

  it("the footer and G then V go to the floor vote list", () => {
    const links = FOOTER_COLUMNS.flatMap((c) => c.links);
    expect(links).toContainEqual(["/votes", "Recent floor votes"]);
    const key = { key: "v", metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, target: null } as never;
    expect(interpretKey(key, "g", { pathname: "/" }).action).toEqual({ type: "go", href: "/votes" });
  });
});

describe("the sign-in return path", () => {
  it("a malformed escape falls back instead of throwing", () => {
    expect(decodeNext("%E0%A4%A")).toBe("/w");
    expect(decodeNext(encodeURIComponent("/bills?state=wa"))).toBe("/bills?state=wa");
    expect(decodeNext(encodeURIComponent("//evil.example"))).toBe("/w");
    expect(decodeNext(undefined)).toBe("/w");
  });

  it("/auth/callback with a bad escape redirects safely", async () => {
    for (const bad of ["%E0%A4%A", "%"]) {
      const req = new NextRequest(`https://kestrel.test/auth/callback?next=${bad}`, {
        headers: { cookie: `kestrel_next=${bad}` },
      });
      const res = await authCallback(req);
      expect(res.status).toBe(307);
      const to = new URL(res.headers.get("location")!);
      expect(to.origin).toBe("https://kestrel.test");
      expect(to.pathname).toBe("/sign-in");
      expect(to.searchParams.get("redirect_url")).toBe("/w");
    }
  });
});

describe("state codes", () => {
  it("are own keys of STATE_NAMES", () => {
    for (const x of ["constructor", "__proto__", "toString", "hasOwnProperty", "valueOf", ""]) expect(isStateCode(x), x).toBe(false);
    expect(isStateCode("wa")).toBe(true);
    expect(isStateCode("pr")).toBe(true);
    expect(isStateCode("dc")).toBe(true);
    expect(isStateCode("WA")).toBe(false);
    expect(isStateCode(undefined)).toBe(false);
  });

  it("no file tests membership with `in STATE_NAMES`", () => {
    const hits = ["app", "components", "lib"]
      .flatMap((d) => sources(join(WEB, d)))
      .filter((f) => /\bin STATE_NAMES\b/.test(readFileSync(f, "utf8").replace(/\/\/.*$|\/\*[\s\S]*?\*\//gm, "")))
      .map((f) => relative(WEB, f));
    expect(hits).toEqual([]);
  });
});

describe("bill addresses", () => {
  it("accepts the stored shapes", () => {
    expect(isBillRoute("wa", "2025-2026", "hb-1000")).toBe(true);
    expect(isBillRoute("us", "119", "hr-1")).toBe(true);
    expect(isBillRoute("WA", "2025-2026", "SB-5001")).toBe(true);
    expect(isBillRoute("tx", "891", "hb-2")).toBe(true);
    expect(isBillRoute("la", "2024 1st Extraordinary Session", "hb-2")).toBe(true);
    // California special session types carry a digit; Illinois numbers run to 7 digits (both in production).
    expect(isBillRoute("ca", "20252026", "abx1-2")).toBe(true);
    expect(isBillRoute("il", "104th", "am-1040505")).toBe(true);
    expect(parseBillSlug("abx1-2")).toEqual({ billType: "ABX1", baseNumber: 2 });
    expect(parseBillSlug("am-1040505")).toEqual({ billType: "AM", baseNumber: 1040505 });
    expect(isBillRoute("wa", "2025-2026", "1hb-2")).toBe(false);
  });

  it("rejects an unknown legislature, a bad session, or a bad bill", () => {
    expect(isBillRoute("zz", "abc", "x")).toBe(false);
    expect(isBillRoute("constructor", "2025-2026", "hb-1000")).toBe(false);
    expect(isBillRoute("w", "2025-2026", "hb-1000")).toBe(false);
    expect(isBillRoute("wa1", "2025-2026", "hb-1000")).toBe(false);
    expect(isBillRoute("wa", "../etc", "hb-1000")).toBe(false);
    expect(isBillRoute("wa", "", "hb-1000")).toBe(false);
    expect(isBillRoute("wa", "x".repeat(81), "hb-1000")).toBe(false);
    expect(isBillRoute("wa", "2025-2026", "x")).toBe(false);
    expect(isBillRoute("wa", "2025-2026", "hb-")).toBe(false);
    expect(isBillRoute("wa", "2025-2026", "hb-1234567890")).toBe(false);
  });

  it("/bills/zz/abc/x is a 404 with no database call", async () => {
    dbCalls.count = 0;
    expect(await loadBill("zz", "abc", "x")).toBeNull();
    expect(await billTermRedirect("zz", "abc", "x", "", {})).toBeNull();
    const params = Promise.resolve({ state: "zz", session: "abc", id: "x" });
    const searchParams = Promise.resolve({});
    const pages = [
      (await import("@/app/(public)/bills/[state]/[session]/[id]/page")).default,
      (await import("@/app/(public)/bills/[state]/[session]/[id]/text/page")).default,
      (await import("@/app/embed/bills/[state]/[session]/[id]/page")).default,
    ];
    for (const page of pages) {
      await expect((page as (p: unknown) => Promise<unknown>)({ params, searchParams })).rejects.toThrow(/NEXT_HTTP_ERROR_FALLBACK;404|NEXT_NOT_FOUND/);
    }
    expect(dbCalls.count).toBe(0);
  });
});

describe("page titles", () => {
  /** Every page.tsx under app/, with its app-directory path. */
  function pages(dir = APP): { file: string; path: string }[] {
    const out: { file: string; path: string }[] = [];
    for (const name of readdirSync(dir)) {
      const full = join(dir, name);
      if (statSync(full).isDirectory()) out.push(...pages(full));
      else if (/^page\.tsx?$/.test(name)) {
        const segs = relative(APP, dir).split(sep).filter((s) => s && !/^\(.*\)$/.test(s));
        out.push({ file: full, path: "/" + segs.join("/") });
      }
    }
    return out;
  }

  it("every public page exports a title or generateMetadata", () => {
    const publicPages = pages().filter((p) => (PUBLIC_ROUTES as readonly string[]).includes(p.path));
    expect(publicPages.length).toBeGreaterThan(20);
    const missing = publicPages
      .filter((p) => {
        const src = readFileSync(p.file, "utf8");
        return !/export async function generateMetadata\b/.test(src) && !/export const metadata\b[^=]*=\s*\{[^}]*\btitle\b/.test(src);
      })
      .map((p) => p.path);
    expect(missing).toEqual([]);
  });

  it("the site description names every legislature Kestrel tracks (C-5)", () => {
    const layout = readFileSync(join(APP, "layout.tsx"), "utf8");
    expect(layout).toContain(
      "Kestrel tracks all 50 state legislatures, D.C., Puerto Rico, and Congress: bills, hearings, roll call votes, and who represents you.",
    );
    expect(layout).not.toContain("Washington State Legislature");
  });
});

describe("member score links", () => {
  it("each score links to a voting record filter that exists", () => {
    const values = VOTE_FILTERS.map((f) => f.value as string);
    for (const [score, filter] of Object.entries(SCORE_FILTERS)) expect(values, score).toContain(filter);
    // The votes behind each figure: missed votes are the roll calls not voted on; party unity and
    // the spectrum score are computed over the member's Aye and Nay votes.
    expect(SCORE_FILTERS).toEqual({ missedVoteRate: "nv", partyUnity: "voted", idealPoint: "voted" });
  });

  it("the member page links every score through SCORE_FILTERS, never a written filter", () => {
    const src = readFileSync(join(APP, "(public)/people/[id]/page.tsx"), "utf8");
    expect(src).not.toMatch(/scoreVotes\("/);
    expect(src.match(/scoreVotes\(SCORE_FILTERS\.\w+\)/g)).toHaveLength(3);
  });
});

describe("names", () => {
  it("one form for Congress", () => {
    expect(congressName(119)).toBe("119th Congress");
    expect(congressName("111")).toBe("111th Congress");
    expect(congressName("112")).toBe("112th Congress");
    expect(congressName("101")).toBe("101st Congress");
    expect(congressName("2025")).toBeNull();
    expect(legislatureName({ abbr: "us", name: "United States" })).toBe("Congress");
    expect(legislatureName({ kind: "federal", name: "United States" })).toBe("Congress");
    expect(legislatureName({ abbr: "wa", name: "Washington" })).toBe("Washington");
    expect(legislatureLabel({ abbr: "us", name: "United States" })).toBe("Congress");
  });

  it("the name suffix carries the U.S. House state and seat, and a senator's state", () => {
    expect(partySuffix("Democratic", suffixDistrict({ kind: "congress", district: "WA-9" }))).toBe("D-WA-9");
    expect(partySuffix("Republican", suffixDistrict({ kind: "congress", district: "ak-al" }))).toBe("R-AK-AL");
    expect(partySuffix("Democratic", suffixDistrict({ kind: "us-senate", district: null, seatLabel: "WA, class 1" }))).toBe("D-WA");
    expect(partySuffix("Republican", suffixDistrict({ kind: "us-senate", district: null, seatLabel: null }))).toBe("R");
    expect(partySuffix("Democratic", suffixDistrict({ kind: "lower", district: "15" }))).toBe("D-15");
  });

  it("no page splits the U.S. House code down to its number", () => {
    const hits = ["app", "components"]
      .flatMap((d) => sources(join(WEB, d)))
      .filter((f) => readFileSync(f, "utf8").includes('district?.split("-")[1]'))
      .map((f) => relative(WEB, f));
    expect(hits).toEqual([]);
  });

  it("no stage label is read around stageLabel", () => {
    const hits = ["app", "components", "lib"]
      .flatMap((d) => sources(join(WEB, d)))
      .filter((f) => !f.endsWith(join("lib", "stages.ts")) && readFileSync(f, "utf8").includes("STAGE_LABELS["))
      .map((f) => relative(WEB, f));
    expect(hits).toEqual([]);
  });
});
