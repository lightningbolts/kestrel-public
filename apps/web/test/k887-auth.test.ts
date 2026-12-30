// K-887 (decision 0788): a signed-in reader on /sign-in or /sign-up goes on to the validated
// return path, but only once their application identity resolves (a valid Click session with no
// email and no app.users row must not loop between /sign-in and /w). The session claims also carry
// the identity for the avatar fallback.
import { beforeEach, describe, expect, it, vi } from "vitest";

const { accessTokenFromCookies, verifyAccessToken } = vi.hoisted(() => ({
  accessTokenFromCookies: vi.fn(),
  verifyAccessToken: vi.fn(),
}));

vi.mock("@/lib/supabase", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/supabase")>()),
  authConfig: () => ({ url: "https://auth.test", key: "test", cookieDomain: undefined }),
  accessTokenFromCookies,
  verifyAccessToken,
}));

const { userFor, signIn } = vi.hoisted(() => ({
  userFor: vi.fn(),
  signIn: vi.fn(),
}));
vi.mock("@/lib/db", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/db")>()),
  userFor,
  signIn,
}));

let jar: { name: string; value: string }[] = [];
vi.mock("next/headers", () => ({
  cookies: async () => ({ getAll: () => jar, get: () => undefined, set: () => undefined }),
}));

import { sessionProfile, signedInDestination, signedInWithoutAccount } from "@/lib/auth";

beforeEach(() => {
  accessTokenFromCookies.mockReset();
  verifyAccessToken.mockReset();
  accessTokenFromCookies.mockReturnValue("access-token");
  verifyAccessToken.mockResolvedValue({
    sub: "click-user-1",
    email: "ada@kestrel.test",
    user_metadata: { full_name: "Ada Lovelace", avatar_url: "https://img.test/ada.png" },
  });
  userFor.mockReset();
  signIn.mockReset();
  jar = [];
});

function signedIn() {
  jar = [{ name: "sb-x-auth-token", value: "abc" }];
  // A known user, so the session resolves to an application identity.
  userFor.mockResolvedValue("user-1");
}

function signedInUnresolvable() {
  jar = [{ name: "sb-x-auth-token", value: "abc" }];
  // No email and no existing row: app.sign_in returns null, so no app user resolves.
  userFor.mockResolvedValue(null);
  signIn.mockResolvedValue(null);
}

describe("signedInDestination", () => {
  it("is null when signed out", async () => {
    expect(await signedInDestination("/bills")).toBeNull();
    expect(userFor).not.toHaveBeenCalled();
  });

  it("keeps a safe return path once the app user resolves", async () => {
    signedIn();
    expect(await signedInDestination("/bills/wa")).toBe("/bills/wa");
    expect(await signedInDestination("/w?tab=2")).toBe("/w?tab=2");
  });

  it("falls back to /w for an unsafe or empty path", async () => {
    signedIn();
    expect(await signedInDestination("https://evil.test/x")).toBe("/w");
    expect(await signedInDestination(undefined)).toBe("/w");
    expect(await signedInDestination([])).toBe("/w");
  });

  it("never loops back to the auth pages", async () => {
    signedIn();
    expect(await signedInDestination("/sign-in")).toBe("/w");
    expect(await signedInDestination("/sign-up")).toBe("/w");
    expect(await signedInDestination("/sign-in?x=1")).toBe("/w");
    expect(await signedInDestination("/sign-up#section")).toBe("/w");
  });

  it("stays on the form when the session cannot resolve an account", async () => {
    signedInUnresolvable();
    expect(await signedInDestination("/w")).toBeNull();
  });
});

describe("signedInWithoutAccount", () => {
  it("is false when signed out", async () => {
    expect(await signedInWithoutAccount()).toBe(false);
  });

  it("is false when the app user resolves", async () => {
    signedIn();
    expect(await signedInWithoutAccount()).toBe(false);
  });

  it("is true when the session is valid but no app user resolves", async () => {
    signedInUnresolvable();
    expect(await signedInWithoutAccount()).toBe(true);
  });
});

describe("sessionProfile", () => {
  it("reads the name, email, and avatar from the claims", async () => {
    signedIn();
    expect(await sessionProfile()).toEqual({
      email: "ada@kestrel.test",
      name: "Ada Lovelace",
      avatarUrl: "https://img.test/ada.png",
    });
  });

  it("is empty when signed out", async () => {
    expect(await sessionProfile()).toEqual({ email: null, name: null, avatarUrl: null });
  });
});
