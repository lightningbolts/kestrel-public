// K-601 (decision 0623), findings #1 and #34: a signed-out page visit to a real private route goes
// to sign-in and comes back; JSON and API callers keep 401; an address with no route reaches Next
// for its styled 404; and a prefetch without a session gets a bare 401, never a redirect Next would cache (K-922).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { gate, isKnownPath, isPrivatePath } from "@/lib/route";
import { memoryLimiter } from "@/lib/ratelimit";

const LIMITER = () => memoryLimiter();

function request(over: Record<string, unknown> = {}) {
  return gate(
    {
      pathname: "/w",
      sessionUserId: null,
      ip: "198.51.100.50",
      wantsJson: false,
      method: "GET",
      ...over,
    },
    LIMITER(),
  );
}

describe("a signed-out page visit", () => {
  it("goes to sign-in with the address it asked for", async () => {
    const res = await request();
    expect(res?.status).toBe(302);
    expect(res?.headers.get("location")).toBe("/sign-in?redirect_url=%2Fw");
  });

  it("keeps the query string in redirect_url", async () => {
    const res = await request({ pathname: "/w/acme/lists/1", search: "?view=board" });
    expect(res?.status).toBe(302);
    expect(res?.headers.get("location")).toBe("/sign-in?redirect_url=%2Fw%2Facme%2Flists%2F1%3Fview%3Dboard");
  });

  it("redirects other real private pages too", async () => {
    for (const pathname of ["/account", "/w/acme", "/w/acme/settings"]) {
      const res = await request({ pathname });
      expect(res?.status, pathname).toBe(302);
      expect(res?.headers.get("location"), pathname).toBe(`/sign-in?redirect_url=${encodeURIComponent(pathname)}`);
    }
  });

  it("keeps the 401 JSON answer for a JSON request", async () => {
    const res = await request({ wantsJson: true });
    expect(res?.status).toBe(401);
    expect(await res!.json()).toEqual({ error: "sign in required" });
  });
});

describe("a prefetch of a private page", () => {
  it("gets an empty 401, so Next never keeps the sign-in page as the link's content (decision 0823)", async () => {
    const res = await request({ prefetch: true });
    expect(res?.status).toBe(401);
    expect(res?.headers.get("location")).toBeNull();
    expect(res?.headers.get("cache-control")).toBe("private, no-store");
    expect(await res!.text()).toBe("");
  });

  it("is not sent by the footer's Your workspaces link, so public pages log no 401", () => {
    const source = readFileSync(join(__dirname, "../components/FooterGroup.tsx"), "utf8");
    expect(source).toContain('prefetch={href === "/w" ? false : undefined}');
  });
});

describe("an address with no route", () => {
  it("is not blocked, so Next renders its own 404", async () => {
    for (const pathname of ["/this-page-does-not-exist", "/nowhere", "/api/anything", "/healthz"]) {
      expect(isKnownPath(pathname), pathname).toBe(false);
      const res = await request({ pathname, wantsJson: true });
      expect(res, pathname).toBeNull();
    }
  });

  it("is not mistaken for a private one", () => {
    expect(isPrivatePath("/this-page-does-not-exist")).toBe(false);
    expect(isPrivatePath("/w/acme/anything")).toBe(true);
  });
});
