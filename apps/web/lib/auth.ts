// Sessions come from Click's Supabase Auth; users, memberships, and roles live in app tables
// (spec section 6, docs/decisions/0028-click-sign-in.md).
import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import { signIn, userFor } from "@/lib/db";
import { hasAuthCookie } from "@/lib/edgeCache";
import { perRequest } from "@/lib/requestCache";
import { accessTokenFromCookies, authClient, fetchAuthUser, authConfig, avatarFromClaims, nameFromClaims, safeNext, verifyAccessToken, type Claims } from "@/lib/supabase";

/** A Supabase client on this request's cookies, or null when sign-in is not configured. */
export async function requestAuthClient() {
  const config = authConfig();
  if (!config) return null;
  const store = await cookies();
  return authClient(config, {
    getAll: () => store.getAll(),
    setAll(list) {
      try {
        for (const { name, value, options } of list) store.set(name, value, options);
      } catch {
        // A server component cannot set cookies; the middleware refreshes them.
      }
    },
  });
}

// Identity never rides on React's cache(): its store hangs off a module-level request pointer that can
// stay on an old request inside a Workers isolate, and then every later request would get the old
// request's result, signed out or another user's (K-925, decision 0826). Each call reads this request's
// own cookies, and the memos below are keyed by the request's context AND this exact access token, so a
// result can never reach a different token even if the context were shared.

/** Warn once a request about a lost identity. The reason is a short code: no token, no personal data. */
const warnLost = perRequest((where: string, reason: string) => {
  console.warn(`auth.${where} failed`, { reason });
  return true;
});

/**
 * This request's access token, or null when it holds none. Reads the request's cookies on every call;
 * nothing here is remembered between calls.
 */
async function requestToken(): Promise<string | null> {
  const store = await cookies();
  // No auth cookie, no session: skip the client and the key fetch (K-415, decision 0473).
  if (!hasAuthCookie(store.getAll().map((c) => c.name))) return null;
  if (!authConfig()) {
    warnLost("sessionClaims", "not-configured");
    return null;
  }
  // A server component cannot write cookies, so this read must never refresh: a refresh here would
  // rotate the refresh token at Click and then throw the new one away (the `setAll` catch swallows
  // it), signing the reader out on the next real navigation. Verify the access token it already
  // holds against Click's JWKS, exactly like the middleware prefetch path (K-887, decision 0788).
  // Only the middleware's non-prefetch path may refresh, and it rewrites the request cookies.
  const token = accessTokenFromCookies(() => store.getAll());
  if (!token) warnLost("sessionClaims", "malformed");
  return token;
}

/** The claims of one access token, checked against Click's published signing keys. */
const claimsOfToken = perRequest(async (token: string): Promise<Claims | null> => {
  const config = authConfig();
  if (!config) return null;
  return verifyAccessToken(token, config.url, config.key, (reason) => {
    warnLost("sessionClaims", reason);
  });
});

/** The verified session's claims, for this request's own token. */
async function sessionClaims(): Promise<Claims | null> {
  const token = await requestToken();
  return token ? claimsOfToken(token) : null;
}

/** True when the request has a signed-in Click session. */
export async function hasSession(): Promise<boolean> {
  return (await sessionClaims()) !== null;
}

/**
 * Where a signed-in reader on /sign-in or /sign-up goes: the validated return path, or /w. The
 * return path never points back at the auth pages, or the redirect would loop (K-887). Null means
 * the reader is signed out, or signed in but without a resolvable Kestrel account (no email and no
 * existing app.users row): only a resolvable identity is redirected, so /sign-in and /w cannot
 * bounce each other forever (K-887 review).
 */
export async function signedInDestination(redirectUrl: string | string[] | undefined): Promise<string | null> {
  if (!(await hasSession())) return null;
  const userId = await currentUserId().catch(() => null);
  if (!userId) return null;
  const candidate = Array.isArray(redirectUrl) ? redirectUrl[0] : redirectUrl;
  const next = safeNext(candidate);
  // Compare the normalized pathname, not the whole string, so `/sign-in?x=1` and `/sign-up#section`
  // also fall back to /w instead of bouncing back to the auth pages (K-887 review).
  const pathname = new URL(next, "https://kestrel.invalid").pathname;
  return pathname === "/sign-in" || pathname === "/sign-up" ? "/w" : next;
}

/** True when the reader has a valid Click session but Kestrel cannot resolve their app user. */
export async function signedInWithoutAccount(): Promise<boolean> {
  if (!(await hasSession())) return false;
  return (await currentUserId().catch(() => null)) === null;
}

/** The profile picture URL from Click's auth session metadata, if any. */
export async function sessionAvatar(): Promise<string | null> {
  try {
    const claims = await sessionClaims();
    return claims ? avatarFromClaims(claims) : null;
  } catch {
    return null;
  }
}

/** The reader's identity straight from the session claims, for the avatar's fallback (K-887). */
export async function sessionProfile(): Promise<{ email: string | null; name: string | null; avatarUrl: string | null }> {
  try {
    const claims = await sessionClaims();
    if (!claims) return { email: null, name: null, avatarUrl: null };
    return {
      email: claims.email ?? null,
      name: nameFromClaims(claims),
      avatarUrl: avatarFromClaims(claims),
    };
  } catch {
    return { email: null, name: null, avatarUrl: null };
  }
}

function profileOf(claims: Claims): { email: string; name: string | null } | null {
  return claims.email ? { email: claims.email, name: nameFromClaims(claims) } : null;
}

/** The app.users id for one access token. A rejected lookup is dropped, so a retry runs again. */
const userIdOfToken = perRequest(async (token: string): Promise<string | null> => {
  const claims = await claimsOfToken(token);
  if (!claims) return null;
  // A known user is a read with no lock (K-191). signIn runs only for a new or deleted account:
  // it creates the user, or throws for a deleted one.
  const known = await userFor(claims.sub);
  if (known) return known;
  const id = await signIn(claims.sub, profileOf(claims));
  if (!id) warnLost("currentUserId", "no-account");
  return id;
});

/** The app.users id for this request's session, or null when signed out. */
export async function currentUserId(): Promise<string | null> {
  const token = await requestToken();
  return token ? userIdOfToken(token) : null;
}

/**
 * The refreshed user id and, when Click's Auth server reports it confirmed, the verified email.
 * Invitations are matched to the email, and a session token keeps the email it was issued with
 * until it expires, so the email comes from Click's Auth server (getUser), not from the token's
 * claims. Domain joining (decision 0129) uses the verified email; the browser never supplies it.
 */
export async function verifiedAccount(): Promise<{ userId: string; email: string | null; verifiedEmail: string | null } | null> {
  const store = await cookies();
  const config = authConfig();
  const token = config ? accessTokenFromCookies(() => store.getAll()) : null;
  if (!token) return null;
  const claims = await sessionClaims();
  if (!claims) return null;
  // Ask Click's Auth server directly with the verified access token. Building the @supabase/ssr
  // client here would emit INITIAL_SESSION through getSession(), which can refresh inside the expiry
  // margin and rotate the refresh token in a server component that cannot save it (decision 0788).
  const user = await fetchAuthUser(config!, token);
  if (!user || user.id !== claims.sub) return null;
  const email = user.email;
  // signIn answers for the account as it is now, and throws for a deleted one.
  const userId = await signIn(claims.sub, email ? { email, name: nameFromClaims(claims) } : null);
  if (!userId) return null;
  return { userId, email: email ?? null, verifiedEmail: email && user.email_confirmed_at ? email : null };
}

/** Like currentUserId, but first refreshes the email and name from Click's Auth server. */
export async function syncedUserId(): Promise<string | null> {
  return (await verifiedAccount())?.userId ?? null;
}

/** For accepting an invitation: the refreshed user id, or a redirect to sign-in. */
export async function requireSyncedUserId(back = "/w"): Promise<string> {
  const id = await syncedUserId();
  if (!id) redirect(`/sign-in?redirect_url=${encodeURIComponent(back)}`);
  return id;
}

/** For pages and server actions: the user id, or a redirect to sign-in. */
export async function requireUserId(back = "/w"): Promise<string> {
  const id = await currentUserId();
  if (!id) {
    back = safeNext((await headers()).get("x-kestrel-path"), safeNext(back));
    redirect(`/sign-in?redirect_url=${encodeURIComponent(back)}`);
  }
  return id;
}
