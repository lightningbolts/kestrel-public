// Sign-in for assistants (decision 0157, point 2 and answer 1). The Worker is its own OAuth 2.1
// authorization server through @cloudflare/workers-oauth-provider: grants and tokens live in the
// OAUTH_KV namespace, clients register themselves (dynamic client registration), and every code
// exchange needs PKCE. The user signs in through the normal Click sign-in and approves the
// assistant on /oauth/authorize; the grant's props hold the app.users id, so a token acts as that
// user and no one else. The provider serves its own endpoints (metadata, token, registration),
// which the Next.js route handlers forward to, and checks the token on /mcp before handleMcp runs.
import { OAuthProvider, getOAuthApi, type OAuthHelpers, type OAuthProviderOptions } from "@cloudflare/workers-oauth-provider";
import { asUser, bindWorkspace, readPublic, type TxOptions } from "@/lib/db";
import { sharedRead } from "@/lib/cache";
import { inPersonalWorkspace } from "@/lib/data/personal";
import { memoryKV, type KV } from "./kv";
import { handleMcp, userTier, type McpLimiter } from "./server";
import { PER_MINUTE, type Tier } from "./tiers";
import { dbHealth, kvUsage } from "./usage";

/** The one scope: read what the user can read. Version 1 has no writes. */
export const SCOPE = "kestrel.read";
export const ACCESS_TOKEN_TTL = 60 * 60;
export const REFRESH_TOKEN_TTL = 30 * 24 * 60 * 60;

type RateBinding = { limit(options: { key: string }): Promise<{ success: boolean }> };

export type McpEnv = {
  OAUTH_KV: KV;
  MCP_USAGE: KV;
  MCP_RATE_LIMITER?: RateBinding;
  MCP_FREE_RATE_LIMITER?: RateBinding;
};

export type WorkerCtx = { waitUntil(p: Promise<unknown>): void; passThroughOnException(): void; props?: unknown };

/** Fixed one-minute windows in memory, for `next dev` and tests. */
export function memoryMcpLimiter(now: () => number = Date.now): McpLimiter {
  const windows = new Map<string, { start: number; count: number }>();
  return {
    async allow(kind, userId) {
      const key = `${kind}:${userId}`;
      const t = now();
      const w = windows.get(key);
      if (!w || t - w.start >= 60_000) {
        windows.set(key, { start: t, count: 1 });
        return true;
      }
      w.count += 1;
      return w.count <= PER_MINUTE[kind];
    },
  };
}

let devEnv: McpEnv | undefined;
let devLimiter: McpLimiter | undefined;

/** The Worker's bindings and execution context, or in-memory stand-ins outside Workers. */
export async function mcpRuntime(): Promise<{ env: McpEnv; ctx: WorkerCtx; limiter: McpLimiter }> {
  let env: Record<string, unknown> | undefined;
  let ctx: WorkerCtx | undefined;
  try {
    const { getCloudflareContext } = await import("@opennextjs/cloudflare");
    const cf = await getCloudflareContext({ async: true });
    env = cf.env as unknown as Record<string, unknown>;
    ctx = cf.ctx as unknown as WorkerCtx;
  } catch {
    env = undefined;
  }
  const fallback = (devEnv ??= { OAUTH_KV: memoryKV(), MCP_USAGE: memoryKV() });
  const merged: McpEnv = {
    OAUTH_KV: (env?.OAUTH_KV as KV | undefined) ?? fallback.OAUTH_KV,
    MCP_USAGE: (env?.MCP_USAGE as KV | undefined) ?? fallback.MCP_USAGE,
    MCP_RATE_LIMITER: env?.MCP_RATE_LIMITER as RateBinding | undefined,
    MCP_FREE_RATE_LIMITER: env?.MCP_FREE_RATE_LIMITER as RateBinding | undefined,
  };
  const paid = merged.MCP_RATE_LIMITER;
  const free = merged.MCP_FREE_RATE_LIMITER;
  const limiter: McpLimiter =
    paid && free
      ? { allow: async (kind, userId) => (await (kind === "paid" ? paid : free).limit({ key: userId })).success }
      : (devLimiter ??= memoryMcpLimiter());
  return { env: merged, ctx: ctx ?? { waitUntil: () => undefined, passThroughOnException: () => undefined }, limiter };
}

/** The user's plan, kept in MCP_USAGE for 5 minutes so a free call that hits the cache reads no database. */
export function cachedTier(kv: KV, read: (userId: string) => Promise<Tier>): (userId: string) => Promise<Tier> {
  return async (userId) => {
    const key = `mcp:tier:${userId}`;
    const seen = (await kv.get(key)) as Tier | null;
    if (seen) return seen;
    const tier = await read(userId);
    await kv.put(key, tier, { expirationTtl: 300 });
    return tier;
  };
}

/** What the token check hands the MCP handler. */
export type GrantProps = { userId: string };

export type McpHandlerOptions = {
  /** Tests run the database work on one connection. */
  tx?: TxOptions;
  limiter?: McpLimiter;
  shared?: typeof sharedRead;
};

export function providerOptions(origin: string, options: McpHandlerOptions = {}): OAuthProviderOptions<McpEnv> {
  return {
    apiRoute: "/mcp",
    apiHandler: {
      async fetch(request: Request, env: McpEnv, ctx: WorkerCtx) {
        const props = ctx.props as GrantProps | undefined;
        if (!props?.userId) return Response.json({ error: "invalid_token" }, { status: 401 });
        const limiter = options.limiter ?? (await mcpRuntime()).limiter;
        return handleMcp(request, {
          userId: props.userId,
          origin,
          limiter,
          usage: kvUsage(env.MCP_USAGE),
          dbBusy: dbHealth(env.MCP_USAGE, async () => {
            await readPublic("select 1", [], options.tx);
          }),
          shared: options.shared ?? sharedRead,
          tierOf: cachedTier(env.MCP_USAGE, (id) => userTier(id, options.tx)),
          tx: options.tx,
        });
      },
    },
    defaultHandler: { fetch: async () => new Response("Not found", { status: 404 }) },
    authorizeEndpoint: "/oauth/authorize",
    tokenEndpoint: "/oauth/token",
    clientRegistrationEndpoint: "/oauth/register",
    scopesSupported: [SCOPE],
    accessTokenTTL: ACCESS_TOKEN_TTL,
    refreshTokenTTL: REFRESH_TOKEN_TTL,
    resourceMetadata: {
      resource: `${origin}/mcp`,
      authorization_servers: [origin],
      scopes_supported: [SCOPE],
      bearer_methods_supported: ["header"],
      resource_name: "Kestrel",
    },
  } as unknown as OAuthProviderOptions<McpEnv>;
}

/** The site's origin for links and OAuth metadata: the request's own, so `next dev` works too. */
export function originOf(request: Request): string {
  return new URL(request.url).origin;
}

/** Hand a request to the provider: metadata, token, registration, or the checked /mcp call. */
export async function serveOAuth(request: Request, options: McpHandlerOptions = {}): Promise<Response> {
  const { env, ctx } = await mcpRuntime();
  const provider = new OAuthProvider(providerOptions(originOf(request), options));
  return provider.fetch(request, env as never, ctx as never);
}

/**
 * Workers KV takes about one write a second to one key. An assistant that trades its code at once
 * can hit that on the grant the approval just wrote, and the provider then answers 429
 * temporarily_unavailable without spending the code. Wait a second and try once more, so the
 * first connection does not fail on a limit the user cannot see.
 */
export async function exchangeWithRetry(
  request: Request,
  serve: (request: Request) => Promise<Response> = serveOAuth,
  wait: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
): Promise<Response> {
  const body = await request.arrayBuffer();
  const again = () => new Request(request.url, { method: request.method, headers: request.headers, body });
  const first = await serve(again());
  if (first.status !== 429) return first;
  await wait(1100);
  return serve(again());
}

export async function oauthHelpers(origin: string): Promise<OAuthHelpers> {
  const { env } = await mcpRuntime();
  return getOAuthApi(providerOptions(origin), env as never);
}

// ---------------------------------------------------------------------------------------------
// Connected assistants: list, record, revoke

export type ConnectedAssistant = { grantId: string; clientId: string; name: string; connectedAt: Date };

export async function connectedAssistants(helpers: OAuthHelpers, userId: string): Promise<ConnectedAssistant[]> {
  const out: ConnectedAssistant[] = [];
  let cursor: string | undefined;
  do {
    const page = await helpers.listUserGrants(userId, { cursor, limit: 100 });
    for (const g of page.items) {
      const meta = (g.metadata ?? {}) as { clientName?: string };
      out.push({ grantId: g.id, clientId: g.clientId, name: meta.clientName || g.clientId, connectedAt: new Date(g.createdAt * 1000) });
    }
    cursor = page.cursor;
  } while (cursor);
  return out.sort((a, b) => b.connectedAt.getTime() - a.connectedAt.getTime());
}

/**
 * One app.audit_log row per workspace the user belongs to, for a grant or a revoke. The log is
 * kept per workspace, so a user with no workspace gets their personal one first, as the first
 * Track does (lib/data/personal.ts).
 */
export async function auditAssistant(
  userId: string,
  action: "mcp.connected" | "mcp.revoked",
  grant: { grantId: string; clientId: string; name: string },
  options: TxOptions = {},
): Promise<void> {
  const entry = {
    action,
    targetType: "mcp_grant",
    targetId: grant.grantId,
    after: { client: grant.name, client_id: grant.clientId },
  };
  const wrote = await asUser(
    userId,
    async (db, client) => {
      const { rows } = await client.query<{ slug: string }>(
        `select w.slug::text as slug from app.memberships m join app.workspaces w on w.id = m.workspace_id
          where m.user_id = $1 and w.deleted_at is null`,
        [userId],
      );
      for (const { slug } of rows) await (await bindWorkspace(db, client, userId, slug)).audit(entry);
      return rows.length;
    },
    options,
  );
  if (wrote === 0) await inPersonalWorkspace(userId, (tx) => tx.audit(entry), options);
}

/** Revoke one of the user's grants, and log it. False when the user holds no such grant. */
export async function revokeAssistant(helpers: OAuthHelpers, userId: string, grantId: string, options: TxOptions = {}): Promise<boolean> {
  const grant = (await connectedAssistants(helpers, userId)).find((g) => g.grantId === grantId);
  if (!grant) return false;
  await helpers.revokeGrant(grantId, userId);
  await auditAssistant(userId, "mcp.revoked", grant, options);
  return true;
}
