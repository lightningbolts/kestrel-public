// The socket's door (K-438, decision 0496). worker.ts sends a WebSocket request for /w/<slug>/live
// here before OpenNext, because a Next route cannot answer with a socket. The checks are the app's
// own: the request goes once more through the OpenNext handler as a plain GET of the same path, so
// middleware.ts applies the session (401) and the user rate limit (429) as on every route, and the
// route (app/w/[ws]/live/route.ts) checks a current membership through lib/db (403). Only then does
// the request reach the workspace's Durable Object, with the scope that route answered.
import { SCOPE_HEADERS } from "./hub";
import { LIVE_BINDING } from "./notify";
import { UUID } from "./notice";

export const LIVE_PATH = /^\/w\/([^/]+)\/live\/?$/;

type Stub = { fetch(request: Request): Promise<Response> };
type Namespace = { idFromName(name: string): unknown; get(id: unknown): Stub };

/** What the live route answers a member: the workspace, the user, and a guest's client. */
export type LiveScope = { workspaceId: string; user: string; client: string | null };

export function isLiveUpgrade(req: Request): boolean {
  return req.headers.get("upgrade")?.toLowerCase() === "websocket" && LIVE_PATH.test(new URL(req.url).pathname);
}

function refuse(status: number, error: string): Response {
  return Response.json({ error }, { status, headers: { "cache-control": "no-store" } });
}

function scopeOf(v: unknown): LiveScope | null {
  if (typeof v !== "object" || v === null) return null;
  const r = v as Record<string, unknown>;
  if (typeof r.workspaceId !== "string" || !UUID.test(r.workspaceId)) return null;
  if (typeof r.user !== "string" || !UUID.test(r.user)) return null;
  if (r.client !== null && (typeof r.client !== "string" || !UUID.test(r.client))) return null;
  return { workspaceId: r.workspaceId, user: r.user, client: r.client };
}

/**
 * Answer a live socket request: `check` runs the app (middleware and route) on a plain GET.
 * A cross-site page cannot open the socket: the Origin must be this site.
 */
export async function liveUpgrade(
  req: Request,
  env: Record<string, unknown>,
  check: (req: Request) => Promise<Response>,
): Promise<Response> {
  const url = new URL(req.url);
  if (req.headers.get("origin") !== url.origin) return refuse(403, "wrong origin");
  const headers = new Headers();
  for (const [k, v] of req.headers) {
    const key = k.toLowerCase();
    if (key === "upgrade" || key === "connection" || key.startsWith("sec-websocket-") || key.startsWith("x-live-")) continue;
    headers.set(k, v);
  }
  headers.set("accept", "application/json");
  const answer = await check(new Request(url.toString(), { method: "GET", headers }));
  if (answer.status !== 200) {
    return refuse(answer.status === 401 || answer.status === 429 ? answer.status : 403, answer.status === 401 ? "sign in required" : answer.status === 429 ? "too many requests" : "not a member");
  }
  let scope: LiveScope | null;
  try {
    scope = scopeOf(await answer.json());
  } catch {
    scope = null;
  }
  if (!scope) return refuse(403, "not a member");
  const ns = env[LIVE_BINDING] as Namespace | undefined;
  if (!ns) return refuse(501, "live sync is off");
  const stub = ns.get(ns.idFromName(scope.workspaceId));
  return stub.fetch(
    new Request("https://live/connect", {
      headers: { upgrade: "websocket", [SCOPE_HEADERS.user]: scope.user, [SCOPE_HEADERS.client]: scope.client ?? "" },
    }),
  );
}
