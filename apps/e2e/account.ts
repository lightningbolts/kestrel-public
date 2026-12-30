// A Click account as the browser holds it: Supabase's session cookie around an unsigned token that
// only the stand-in in setup.ts accepts. No password or real token is involved.
export type Account = { sub: string; email: string };

const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");

/** The cookie's name comes from the Auth server's host, `localhost`. */
export const COOKIE = "sb-localhost-auth-token";

export function sessionCookie({ sub, email }: Account): string {
  const exp = Math.floor(Date.now() / 1000) + 3600;
  const claims = { sub, email, exp, aud: "authenticated", role: "authenticated" };
  const session = {
    access_token: `${b64({ alg: "HS256", typ: "JWT" })}.${b64(claims)}.c2ln`,
    refresh_token: "r",
    expires_at: exp,
    expires_in: 3600,
    token_type: "bearer",
    user: { id: sub, email },
  };
  return `base64-${b64(session)}`;
}

export function readToken(token: string): Account | null {
  try {
    const { sub, email } = JSON.parse(Buffer.from(token.split(".")[1] ?? "", "base64url").toString()) as Account;
    return sub && email ? { sub, email } : null;
  } catch {
    return null;
  }
}
