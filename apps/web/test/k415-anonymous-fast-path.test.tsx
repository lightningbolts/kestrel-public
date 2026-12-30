// K-415 (decision 0473): a request with no Supabase auth cookie skips the auth call, in the
// middleware and in the public layout, and a non-public route still answers 401 without a session.
import { renderToStaticMarkup } from "react-dom/server";
import { NextRequest } from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const authClient = vi.fn(() => ({
  auth: { getClaims: async () => ({ data: { claims: { sub: "click-user-1" } }, error: null }) },
}));
const accessTokenFromCookies = vi.fn(() => "access-token");
const verifyAccessToken = vi.fn(async () => ({ sub: "click-user-1" }));
let jar: { name: string; value: string }[] = [];

vi.mock("@/lib/supabase", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/supabase")>()),
  authConfig: () => ({ url: "https://auth.test", key: "test", cookieDomain: undefined }),
  authClient,
  accessTokenFromCookies,
  verifyAccessToken,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, refresh: () => {}, prefetch: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => jar, get: () => undefined, set: () => undefined }) }));

const middleware = (await import("@/middleware")).default;
const PublicLayout = (await import("@/app/(public)/layout")).default;
const { hasAuthCookie, isAuthCookie } = await import("@/lib/edgeCache");

const request = (path: string, cookie?: string) =>
  new NextRequest(`https://kestrel.test${path}`, { headers: cookie ? { cookie, "cf-connecting-ip": "203.0.113.9" } : { "cf-connecting-ip": "203.0.113.9" } });

beforeEach(() => {
  authClient.mockClear();
  accessTokenFromCookies.mockClear();
  verifyAccessToken.mockClear();
  jar = [];
});

describe("auth cookies", () => {
  it("knows Supabase's session cookie names, whole, split, and mid sign-in", () => {
    for (const n of ["sb-lrgcwnmcscimkmslihxp-auth-token", "sb-x-auth-token.0", "sb-x-auth-token.1", "sb-x-auth-token-code-verifier"]) {
      expect(isAuthCookie(n)).toBe(true);
    }
    for (const n of ["kestrel_districts", "kestrel_ws", "kestrel-bill-open", "__cf_bm", "sb-x-other"]) expect(isAuthCookie(n)).toBe(false);
    expect(hasAuthCookie([])).toBe(false);
  });
});

describe("middleware", () => {
  it("skips the auth call for an anonymous request to a public page", async () => {
    const res = await middleware(request("/bills"));
    expect(res.status).toBe(200);
    expect(authClient).not.toHaveBeenCalled();
  });

  it("skips it with other cookies too", async () => {
    await middleware(request("/bills", "kestrel_districts=wa%7Ccongress%3AWA-7; kestrel-bill-open=panel"));
    expect(authClient).not.toHaveBeenCalled();
  });

  it("sends a workspace page to sign-in and answers its JSON request with 401, without asking Auth", async () => {
    const res = await middleware(request("/w/acme"));
    expect(res.status).toBe(302);
    expect(res.headers.get("location")).toBe("https://kestrel.test/sign-in?redirect_url=%2Fw%2Facme");
    const api = await middleware(
      new NextRequest("https://kestrel.test/w/acme/live", { headers: { accept: "application/json", "cf-connecting-ip": "203.0.113.9" } }),
    );
    expect(api.status).toBe(401);
    expect(authClient).not.toHaveBeenCalled();
  });

  it("verifies the session when the auth cookie is there", async () => {
    const res = await middleware(request("/w/acme", "sb-x-auth-token=abc"));
    expect(authClient).toHaveBeenCalledTimes(1);
    expect(res.status).toBe(200);
  });
});

describe("public layout", () => {
  it("shows Sign in to an anonymous reader without calling Auth", async () => {
    const html = renderToStaticMarkup(await PublicLayout({ children: <p>page</p> }));
    // The header's button is the layout's one session-dependent mark (the footer always links /w).
    expect(html).toContain('class="btn link" href="/sign-in">Sign in</a>');
    expect(html).not.toContain(">Workspace</a>");
    expect(authClient).not.toHaveBeenCalled();
  });

  it("shows Workspace to a signed-in reader", async () => {
    jar = [{ name: "sb-x-auth-token", value: "abc" }];
    const html = renderToStaticMarkup(await PublicLayout({ children: <p>page</p> }));
    expect(html).toContain('class="btn link" href="/w">Workspace</a>');
    expect(verifyAccessToken).toHaveBeenCalled();
  });
});
