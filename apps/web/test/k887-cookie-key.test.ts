// Decision 0792: the session cookie is found by its exact name, so PKCE code-verifier leftovers that
// also contain "-auth-token" never stand in for the session (they signed a real reader out).
import { describe, expect, it } from "vitest";
import { accessTokenFromCookies } from "@/lib/supabase";

// A code verifier as @supabase/ssr stores it (base64 of a JSON string), built here, not a literal.
const VERIFIER = `base64-${Buffer.from(JSON.stringify("verifier")).toString("base64url")}`;
const session = (token: string) =>
  `base64-${Buffer.from(JSON.stringify({ access_token: token, refresh_token: "r" })).toString("base64url")}`;

describe("accessTokenFromCookies", () => {
  it("reads chunked session cookies after code-verifier leftovers", () => {
    const value = session("tok-123");
    const cookies = [
      { name: "sb-abcdefghij-auth-token-flow-025b33f9-code-verifier", value: VERIFIER },
      { name: "sb-abcdefghij-auth-token-code-verifier", value: VERIFIER },
      { name: "sb-abcdefghij-auth-token.1", value: value.slice(20) },
      { name: "sb-abcdefghij-auth-token.0", value: value.slice(0, 20) },
    ];
    expect(accessTokenFromCookies(() => cookies)).toBe("tok-123");
  });
  it("reads an unchunked session cookie and ignores a verifier alone", () => {
    expect(accessTokenFromCookies(() => [{ name: "sb-abcdefghij-auth-token", value: session("tok-9") }])).toBe("tok-9");
    expect(
      accessTokenFromCookies(() => [{ name: "sb-abcdefghij-auth-token-code-verifier", value: VERIFIER }]),
    ).toBeNull();
  });
});
