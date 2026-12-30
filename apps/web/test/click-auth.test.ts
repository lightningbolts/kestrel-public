// Sign-in with Click accounts (docs/decisions/0028-click-sign-in.md): config, the redirect guard,
// the name from the claims, and the middleware without a session.
import { describe, expect, it } from "vitest";
import { NextRequest } from "next/server";
import { authConfig, nameFromClaims, safeNext } from "@/lib/supabase";

describe("authConfig", () => {
  it("is null until both public values are set", () => {
    expect(authConfig({})).toBeNull();
    expect(authConfig({ CLICK_SUPABASE_URL: "https://x.supabase.co" })).toBeNull();
  });
  it("leaves the cookie host-only unless AUTH_COOKIE_DOMAIN is set", () => {
    const base = { CLICK_SUPABASE_URL: "https://x.supabase.co", CLICK_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_x" };
    expect(authConfig(base)?.cookieDomain).toBeUndefined();
    expect(authConfig({ ...base, AUTH_COOKIE_DOMAIN: ".joinclick.co" })?.cookieDomain).toBe(".joinclick.co");
  });
});

describe("safeNext", () => {
  it("keeps paths on this site", () => {
    expect(safeNext("/invite/abc")).toBe("/invite/abc");
    expect(safeNext("/w?tab=2")).toBe("/w?tab=2");
  });
  it("refuses other hosts and empty values", () => {
    for (const bad of [null, "", "https://evil.test/", "//evil.test", "/\\evil.test", "w"]) {
      expect(safeNext(bad)).toBe("/w");
    }
  });
});

describe("nameFromClaims", () => {
  it("prefers full_name, then name, then nothing", () => {
    expect(nameFromClaims({ sub: "u", user_metadata: { full_name: " Ada Lovelace ", name: "Ada" } })).toBe("Ada Lovelace");
    expect(nameFromClaims({ sub: "u", user_metadata: { name: "Ada" } })).toBe("Ada");
    expect(nameFromClaims({ sub: "u", user_metadata: { full_name: "  " } })).toBeNull();
    expect(nameFromClaims({ sub: "u" })).toBeNull();
  });
});

describe("middleware", () => {
  it("returns 401 for a workspace JSON request without a session cookie", async () => {
    process.env.CLICK_SUPABASE_URL = "https://example.supabase.co";
    process.env.CLICK_SUPABASE_PUBLISHABLE_KEY = "sb_publishable_test";
    const { default: middleware } = await import("../middleware");
    const res = await middleware(new NextRequest("http://localhost/w/acme/live", { headers: { accept: "application/json" } }));
    expect(res.status).toBe(401);
  });
});

describe("safeNext against browser normalization", () => {
  it("refuses paths a browser would turn into another host", () => {
    for (const bad of ["/\t/evil.test", "/\n/evil.test", "/\\/evil.test", "/%09/evil.test".replace("%09", "\t")]) {
      expect(safeNext(bad)).toBe("/w");
    }
  });
});

describe("sign-out", () => {
  it("refuses a POST from another origin", async () => {
    const { POST } = await import("../app/auth/sign-out/route");
    const res = await POST(
      new NextRequest("https://kestrel.joinclick.co/auth/sign-out", {
        method: "POST",
        headers: { origin: "https://joinclick.co" },
      }),
    );
    expect(res.status).toBe(403);
  });
});
