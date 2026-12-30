// K-920 (decision 0821): a signed-out reader's recent pages stay in this browser's localStorage,
// ten at most, with no cookie, so the public pages keep their place in the shared edge cache.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { edgeCacheable } from "@/lib/edgeCache";
import {
  addRecentPublic, pageRecentItem, parseRecentPath, readRecentPublic, RECENT_PUBLIC_KEY, RECENT_PUBLIC_MAX, watchRecentView,
} from "@/lib/recentPublic";
import type { SearchItem } from "@/lib/search";

const UUID = "11111111-1111-4111-8111-111111111111";
const memory = (initial: Record<string, string> = {}) => {
  const data = new Map(Object.entries(initial));
  return { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v) };
};
const bill = (n: number): SearchItem => ({
  kind: "bills", id: `id-${n}`, href: `/bills/wa/2025-2026/hb-${n}`, number: `HB ${n}`, title: `Bill ${n}`, context: "WA",
});
/** A page head as PageShell draws it: selector to text. */
const page = (id: string | null, texts: Record<string, string>) => ({
  querySelector: (s: string) =>
    s === "main[data-subject-id]" ? (id ? { getAttribute: () => id } : null) : s in texts ? { textContent: texts[s] } : null,
}) as unknown as Document;
const H1 = "main .head h1";
const EYEBROW = "main .head .eyebrow";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("the stored list", () => {
  it("keeps the ten newest, newest first, each page once", () => {
    const store = memory();
    for (let n = 1; n <= 12; n++) addRecentPublic(bill(n), store);
    addRecentPublic(bill(5), store);
    const hrefs = readRecentPublic(store).map((r) => r.number);
    expect(hrefs).toHaveLength(RECENT_PUBLIC_MAX);
    expect(hrefs.slice(0, 3)).toEqual(["HB 5", "HB 12", "HB 11"]);
    expect(new Set(hrefs).size).toBe(RECENT_PUBLIC_MAX);
  });

  it("reads broken, foreign, or blocked storage as nothing", () => {
    expect(readRecentPublic(memory({ [RECENT_PUBLIC_KEY]: "{oops" }))).toEqual([]);
    expect(readRecentPublic(memory({ [RECENT_PUBLIC_KEY]: '{"a":1}' }))).toEqual([]);
    const rows = [null, { ...bill(1), href: "javascript:alert(1)" }, { ...bill(1), href: "//evil.example/bills/a/b/c" }, { ...bill(1), kind: "votes" }, bill(2)];
    expect(readRecentPublic(memory({ [RECENT_PUBLIC_KEY]: JSON.stringify(rows) })).map((r) => r.id)).toEqual(["id-2"]);
    expect(readRecentPublic(null)).toEqual([]);
    const full = { getItem: () => null, setItem: () => { throw new Error("quota"); } };
    expect(() => addRecentPublic(bill(1), full)).not.toThrow();
  });
});

describe("what a visit records", () => {
  it("keeps bill, vote, and legislator pages only", () => {
    expect(parseRecentPath("/bills/wa/2025-2026/hb-1427")?.kind).toBe("bills");
    expect(parseRecentPath(`/votes/${UUID}`)?.kind).toBe("votes");
    expect(parseRecentPath(`/people/${UUID}`)?.kind).toBe("legislators");
    for (const p of ["/bills", "/votes", "/bills/wa/2025-2026/hb-1427/text", "/w/acme/bills/x", "/reps", "/people/compare"]) expect(parseRecentPath(p), p).toBeNull();
  });

  it("takes real bill sessions, and no address that opens another page", () => {
    for (const p of ["/bills/ca/20252026%20Special%20Session%201/abx1-2", "/bills/us/119/hr-1", "/bills/WA/2025-2026/HB-1427"]) {
      expect(parseRecentPath(p)?.kind, p).toBe("bills");
    }
    const bad = [
      "/bills/%2e%2e/w/acme", "/bills/../w/acme", "/bills/%2E%2E/w/acme", "/bills/.%2e/w/acme", "/bills/%2e/w/acme",
      "/bills/wa/%2e%2e/hb-1", "/bills/wa/2025-2026/%2e%2e", "/bills/wa/%252e%252e/hb-1", "/bills/wa/2025%252f../hb-1",
      "/bills/wa/2025%2f..%2f..%2fw/hb-1", "/bills/wa/2025%5c../hb-1", "/bills/w/acme/hb-1", "/bills/wa/2025-2026/acme",
      "/bills/wa/2025-2026/hb-1?x=1", "/bills/wa/2025-2026/hb-1#x", "/bills\\wa\\2025\\hb-1", "//bills/wa/2025/hb-1",
      "/votes/%2e%2e", `/votes/../people/${UUID}`, `/votes/%2e%2e/people/${UUID}`, `/people/${"-".repeat(36)}`, "",
    ];
    for (const p of bad) expect(parseRecentPath(p), p).toBeNull();
    const rows = bad.map((href, n) => ({ ...bill(n), href }));
    expect(readRecentPublic(memory({ [RECENT_PUBLIC_KEY]: JSON.stringify(rows) }))).toEqual([]);
  });

  it("reads each page's own head", () => {
    expect(pageRecentItem("/bills/wa/2025-2026/sb-5001", page(UUID, { [H1]: "Housing", [EYEBROW]: "ESSB 5001, 2025-2026 Regular Session", [`${EYEBROW} .bill-no`]: "ESSB 5001" }))).toEqual({
      kind: "bills", id: UUID, href: "/bills/wa/2025-2026/sb-5001", number: "ESSB 5001", title: "Housing", context: "WA, 2025-2026 Regular Session",
    });
    expect(pageRecentItem(`/votes/${UUID}`, page(UUID, { [H1]: "HB 1427, Housing", [`${H1} .bill-no`]: "HB 1427", "main .head .lede": "Final passage", [EYEBROW]: "Passed, House floor" }))).toMatchObject({
      number: "HB 1427", title: "Final passage", context: "Passed, House floor",
    });
    expect(pageRecentItem(`/people/${UUID}`, page(UUID, { [H1]: "Ann Example" }))).toMatchObject({ kind: "legislators", title: "Ann Example" });
  });

  it("waits out a skeleton, a missing page, and the page before", () => {
    expect(pageRecentItem(`/people/${UUID}`, page(null, { [H1]: "Legislator not found" }))).toBeNull();
    expect(pageRecentItem(`/people/${UUID}`, page("other", { [H1]: "Someone else" }))).toBeNull();
    expect(pageRecentItem("/bills/wa/2025-2026/hb-2", page(UUID, { [H1]: "Old", [`${EYEBROW} .bill-no`]: "HB 1" }))).toBeNull();
  });

  it("records once the page arrives, and stops watching when the reader leaves", () => {
    const store = memory();
    let doc = page(null, {});
    let changed = () => {};
    const disconnect = vi.fn();
    vi.stubGlobal("window", { localStorage: store, setTimeout: () => 1, clearTimeout: () => undefined });
    vi.stubGlobal("document", { body: {}, querySelector: (s: string) => doc.querySelector(s) });
    vi.stubGlobal("MutationObserver", class { constructor(fn: () => void) { changed = fn; } observe() {} disconnect = disconnect; });
    const stop = watchRecentView(`/people/${UUID}`);
    expect(readRecentPublic()).toEqual([]);
    doc = page(UUID, { [H1]: "Ann Example" });
    changed();
    expect(readRecentPublic().map((r) => r.title)).toEqual(["Ann Example"]);
    expect(disconnect).toHaveBeenCalledTimes(1);
    stop();
    expect(disconnect).toHaveBeenCalledTimes(2);
  });
});

describe("zero cookies", () => {
  it("writes localStorage only, so the next request is still edge cacheable", () => {
    const store = memory();
    const cookie = vi.fn();
    const doc = Object.defineProperty({ ...page(UUID, { [H1]: "Ann Example" }) }, "cookie", { get: () => "", set: cookie });
    vi.stubGlobal("window", { localStorage: store });
    vi.stubGlobal("document", doc);
    watchRecentView(`/people/${UUID}`);
    expect(store.getItem(RECENT_PUBLIC_KEY)).toContain("Ann Example");
    expect(cookie).not.toHaveBeenCalled();
    expect(edgeCacheable(new Request(`https://kestrel.example/people/${UUID}`))).toBe(true);
    const source = readFileSync(join(__dirname, "../lib/recentPublic.ts"), "utf8");
    expect(source).not.toMatch(/document\.cookie|cookies\(|fetch\(|sendBeacon/);
  });
});
