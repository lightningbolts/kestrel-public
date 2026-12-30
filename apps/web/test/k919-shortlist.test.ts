// K-919 (decision 0820): the signed-out shortlist's rules and its storage. It lives in localStorage
// alone, writes no cookie, and trusts nothing it reads back.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { edgeCacheable } from "@/lib/edgeCache";
import {
  parseShortlist,
  readShortlist,
  removeBills,
  saveBill,
  serverShortlist,
  SHORTLIST_KEY,
  SHORTLIST_LIMIT,
  shortlistIds,
  subscribeShortlist,
  withBill,
  withoutBills,
  type SavedBill,
} from "@/lib/localShortlist";

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const bill = (n: number): SavedBill => ({ billId: id(n), identifier: `HB ${n}`, title: `Bill ${n}`, href: `/bills/wa/2027-2028/hb-${n}` });
const many = (n: number) => Array.from({ length: n }, (_, i) => bill(i + 1));

const cookieWrites: string[] = [];
let stored: Map<string, string>;
let refuse = false;

beforeEach(() => {
  stored = new Map();
  refuse = false;
  cookieWrites.length = 0;
  const target = new EventTarget();
  vi.stubGlobal(
    "window",
    Object.assign(target, {
      localStorage: {
        getItem: (k: string) => stored.get(k) ?? null,
        setItem: (k: string, v: string) => {
          if (refuse) throw new Error("QuotaExceededError");
          stored.set(k, v);
        },
        removeItem: (k: string) => {
          if (refuse) throw new Error("SecurityError");
          stored.delete(k);
        },
      },
    }),
  );
  vi.stubGlobal("document", {
    get cookie() {
      return "";
    },
    set cookie(v: string) {
      cookieWrites.push(v);
    },
  });
  vi.stubGlobal("fetch", vi.fn());
});
afterEach(() => vi.unstubAllGlobals());

describe("the stored value", () => {
  it("is no bills when it is missing, broken, or not a list", () => {
    for (const raw of [null, undefined, "", "{", "null", '{"billId":1}', "[1,null,{}]"]) expect(parseShortlist(raw)).toEqual([]);
  });

  it("drops a bill whose id or address is not one this site writes", () => {
    const bad = [
      { ...bill(1), href: "https://evil.test/bills/wa/2027-2028/hb-1" },
      { ...bill(2), href: "//evil.test" },
      { ...bill(3), href: "javascript:alert(1)" },
      { ...bill(4), billId: "4" },
      { ...bill(5), identifier: " " },
    ];
    expect(parseShortlist(JSON.stringify([...bad, bill(6)]))).toEqual([bill(6)]);
  });

  it("drops an address with a dot segment, plain or encoded, which a browser resolves elsewhere", () => {
    for (const dots of [".", "..", "%2e", "%2E%2e", ".%2e", "%2e."]) {
      const href = `/bills/wa/${dots}/hb-1`;
      expect(new URL(href, "https://kestrel.test").pathname, dots).not.toMatch(/^\/bills\/wa\/[^/]+\/hb-1$/);
      expect(parseShortlist(JSON.stringify([{ ...bill(1), href }])), dots).toEqual([]);
      expect(withBill([], { ...bill(1), href }).saved, dots).toBe(false);
    }
    // A session name may still hold a dot.
    const dotted = { ...bill(1), href: "/bills/wa/2027..28/hb-1" };
    expect(parseShortlist(JSON.stringify([dotted]))).toEqual([dotted]);
  });

  it("holds each bill once and at most 25", () => {
    expect(SHORTLIST_LIMIT).toBe(25);
    expect(parseShortlist(JSON.stringify([bill(1), bill(1), bill(2)]))).toEqual([bill(1), bill(2)]);
    expect(parseShortlist(JSON.stringify(many(40)))).toHaveLength(25);
  });
});

describe("saving and removing", () => {
  it("puts the newest first, keeps a repeat once, and refuses a 26th", () => {
    expect(withBill([bill(1)], bill(2)).bills).toEqual([bill(2), bill(1)]);
    expect(withBill([bill(1)], bill(1))).toEqual({ bills: [bill(1)], saved: true, full: false });
    expect(withBill(many(25), bill(26))).toEqual({ bills: many(25), saved: false, full: true });
    expect(withoutBills([bill(1), bill(2)], [id(1).toUpperCase()])).toEqual([bill(2)]);
  });

  it("writes localStorage only: no cookie and no request", () => {
    saveBill(bill(1));
    saveBill(bill(2));
    removeBills([id(1)]);
    expect([...stored.keys()]).toEqual([SHORTLIST_KEY]);
    expect(readShortlist()).toEqual([bill(2)]);
    expect(cookieWrites).toEqual([]);
    expect(fetch).not.toHaveBeenCalled();
    removeBills([id(2)]);
    expect(stored.size).toBe(0);
  });

  it("says so when the browser refuses, and keeps the list it had", () => {
    saveBill(bill(1));
    refuse = true;
    expect(saveBill(bill(2))).toEqual({ bills: [bill(1)], saved: false, full: false });
    expect(readShortlist()).toEqual([bill(1)]);
  });

  it("says whether a removal was stored, with bills left or none", () => {
    saveBill(bill(1));
    saveBill(bill(2));
    refuse = true;
    expect(removeBills([id(1)])).toBe(false);
    expect(removeBills([id(1), id(2)])).toBe(false);
    expect(readShortlist()).toEqual([bill(2), bill(1)]);
    refuse = false;
    expect(removeBills([id(1)])).toBe(true);
    expect(removeBills([id(2)])).toBe(true);
    expect(readShortlist()).toEqual([]);
  });

  it("tells this tab and hears other tabs, and stops when unsubscribed", () => {
    const heard = vi.fn();
    const stop = subscribeShortlist(heard);
    saveBill(bill(1));
    expect(heard).toHaveBeenCalledTimes(1);
    window.dispatchEvent(Object.assign(new Event("storage"), { key: SHORTLIST_KEY }));
    window.dispatchEvent(Object.assign(new Event("storage"), { key: "other" }));
    expect(heard).toHaveBeenCalledTimes(2);
    stop();
    saveBill(bill(2));
    expect(heard).toHaveBeenCalledTimes(2);
  });

  it("gives the same array until the stored value changes, and nothing on the server", () => {
    saveBill(bill(1));
    expect(readShortlist()).toBe(readShortlist());
    expect(serverShortlist()).toEqual([]);
  });
});

describe("ids posted to the server", () => {
  it("keeps ids alone, once each, at most 25", () => {
    expect(shortlistIds("x")).toEqual([]);
    expect(shortlistIds([id(1), id(1), "1; drop table", 5, null])).toEqual([id(1)]);
    expect(shortlistIds(many(40).map((b) => b.billId))).toHaveLength(25);
  });
});

describe("the public pages stay cacheable", () => {
  it("never names a cookie API in the store or the drawer", () => {
    for (const file of ["lib/localShortlist.ts", "components/LocalShortlist.tsx"]) {
      expect(readFileSync(join(process.cwd(), file), "utf8"), file).not.toMatch(/document\s*\.\s*cookie|cookieStore|next\/headers|Set-Cookie/i);
    }
  });

  it("keeps a visitor with saved bills on the shared copy of every page the drawer is on", () => {
    saveBill(bill(1));
    for (const path of ["/bills", "/bills/wa/2027-2028/hb-1", "/votes?list=close", "/hearings"]) {
      expect(edgeCacheable(new Request(`https://kestrel.test${path}`)), path).toBe(true);
    }
  });
});
