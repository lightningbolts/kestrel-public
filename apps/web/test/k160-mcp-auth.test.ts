// K-160 Done when: sign-in for assistants (decision 0157, point 2 and answer 1). /mcp without a
// token, with an expired token, and with a revoked token returns 401. A grant and a revoke each
// write app.audit_log. A recorded initialize, tools/list, and tools/call exchange matches the
// protocol version the server declares. The OAuth discovery routes open without a session, and
// /mcp takes a bearer token, never a session cookie.
import { createHash, randomBytes } from "node:crypto";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { asUser } from "@/lib/db";
import { LIMITS, memoryLimiter } from "@/lib/ratelimit";
import { gate } from "@/lib/route";
import { ACCESS_TOKEN_TTL, connectedAssistants, exchangeWithRetry, memoryMcpLimiter, oauthHelpers, revokeAssistant, auditAssistant, SCOPE, serveOAuth } from "@/lib/mcp/oauth";
import { PROTOCOL_VERSIONS, SERVER_INFO } from "@/lib/mcp/server";
import { BILL_TOOLS } from "@/lib/mcp/tiers";
import { cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const ORIGIN = "http://localhost:3000";
const REDIRECT = "http://127.0.0.1:33418/callback";
let core: Core;
let alice: { id: string; email: string };

const serve = (req: Request) => serveOAuth(req, { limiter: memoryMcpLimiter() });

/** Register a client, approve it as `userId`, and trade the code for tokens, as an assistant does. */
async function connect(userId: string, name = "Test Assistant"): Promise<{ access: string; clientId: string }> {
  const reg = await serve(
    new Request(`${ORIGIN}/oauth/register`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        client_name: name,
        redirect_uris: [REDIRECT],
        token_endpoint_auth_method: "none",
        grant_types: ["authorization_code", "refresh_token"],
        response_types: ["code"],
      }),
    }),
  );
  expect(reg.status).toBe(201);
  const client = (await reg.json()) as { client_id: string };
  const verifier = randomBytes(32).toString("base64url");
  const challenge = createHash("sha256").update(verifier).digest("base64url");
  const helpers = await oauthHelpers(ORIGIN);
  const q = new URLSearchParams({
    response_type: "code",
    client_id: client.client_id,
    redirect_uri: REDIRECT,
    code_challenge: challenge,
    code_challenge_method: "S256",
    state: "s1",
    scope: SCOPE,
  });
  const auth = await helpers.parseAuthRequest(new Request(`${ORIGIN}/oauth/authorize?${q}`));
  const { redirectTo } = await helpers.completeAuthorization({
    request: auth,
    userId,
    metadata: { clientName: name },
    scope: [SCOPE],
    props: { userId },
  });
  const code = new URL(redirectTo).searchParams.get("code")!;
  const tok = await serve(
    new Request(`${ORIGIN}/oauth/token`, {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ grant_type: "authorization_code", code, redirect_uri: REDIRECT, client_id: client.client_id, code_verifier: verifier }),
    }),
  );
  expect(tok.status).toBe(200);
  const body = (await tok.json()) as { access_token: string; expires_in: number };
  expect(body.expires_in).toBe(ACCESS_TOKEN_TTL);
  return { access: body.access_token, clientId: client.client_id };
}

let rpcId = 0;
function mcp(token: string | null, method: string, params?: Record<string, unknown>, version: string = PROTOCOL_VERSIONS[0]): Promise<Response> {
  const headers: Record<string, string> = { "content-type": "application/json", accept: "application/json, text/event-stream", "mcp-protocol-version": version };
  if (token) headers.authorization = `Bearer ${token}`;
  return serve(new Request(`${ORIGIN}/mcp`, { method: "POST", headers, body: JSON.stringify({ jsonrpc: "2.0", id: ++rpcId, method, params }) }));
}

async function auditRows(userId: string, action: string): Promise<{ target_id: string; after: Record<string, unknown> }[]> {
  return asUser(userId, async (_db, c) => {
    const r = await c.query<{ target_id: string; after: Record<string, unknown> }>(
      "select target_id, after from app.audit_log where actor_id = $1 and action = $2 order by id",
      [userId, action],
    );
    return r.rows;
  });
}

beforeAll(async () => {
  core = await makeCore(t);
  alice = await makeUser(t, "Alice");
  await makeWorkspace(alice.id, `alice-${t}`, "Alice firm");
});

afterEach(() => {
  vi.useRealTimers();
});

afterAll(async () => {
  await cleanup(t);
});

describe("tokens", () => {
  it("returns 401 with a resource metadata link and no token", async () => {
    const res = await mcp(null, "tools/list");
    expect(res.status).toBe(401);
    expect(res.headers.get("www-authenticate")).toMatch(/resource_metadata=/);
  });

  it("returns 401 for a token it did not issue", async () => {
    expect((await mcp("not-a-token", "tools/list")).status).toBe(401);
    expect((await mcp("u:g:" + randomBytes(16).toString("hex"), "tools/list")).status).toBe(401);
  });

  it("returns 401 for an expired token", async () => {
    const { access } = await connect(alice.id);
    expect((await mcp(access, "tools/list")).status).toBe(200);
    vi.useFakeTimers({ toFake: ["Date"], now: Date.now() + (ACCESS_TOKEN_TTL + 60) * 1000 });
    expect((await mcp(access, "tools/list")).status).toBe(401);
  });

  it("returns 401 for a revoked token, and logs the grant and the revoke", async () => {
    const { access, clientId } = await connect(alice.id, "Revoke Me");
    const helpers = await oauthHelpers(ORIGIN);
    const grant = (await connectedAssistants(helpers, alice.id)).find((g) => g.clientId === clientId)!;
    expect(grant.name).toBe("Revoke Me");
    await auditAssistant(alice.id, "mcp.connected", grant);
    expect((await mcp(access, "tools/list")).status).toBe(200);
    expect(await revokeAssistant(helpers, alice.id, grant.grantId)).toBe(true);
    expect((await mcp(access, "tools/list")).status).toBe(401);
    expect((await connectedAssistants(helpers, alice.id)).map((g) => g.grantId)).not.toContain(grant.grantId);
    const connected = await auditRows(alice.id, "mcp.connected");
    const revoked = await auditRows(alice.id, "mcp.revoked");
    expect(connected.map((r) => r.target_id)).toContain(grant.grantId);
    expect(revoked.map((r) => r.target_id)).toEqual([grant.grantId]);
    expect(revoked[0]!.after).toMatchObject({ client: "Revoke Me", client_id: clientId });
  });

  it("will not revoke another user's grant", async () => {
    const bob = await makeUser(t, "Bob");
    const { clientId } = await connect(alice.id, "Alice Only");
    const helpers = await oauthHelpers(ORIGIN);
    const grant = (await connectedAssistants(helpers, alice.id)).find((g) => g.clientId === clientId)!;
    expect(await revokeAssistant(helpers, bob.id, grant.grantId)).toBe(false);
    expect((await connectedAssistants(helpers, alice.id)).map((g) => g.grantId)).toContain(grant.grantId);
  });

  it("logs a grant for a user with no workspace in their personal workspace", async () => {
    // The first word of the name gives the personal workspace's slug, so it ends in the tag and cleanup removes it.
    const nora = await makeUser(t, `Nora-${t}`);
    await auditAssistant(nora.id, "mcp.connected", { grantId: "g-nora", clientId: "c-nora", name: "Nora's assistant" });
    expect((await auditRows(nora.id, "mcp.connected")).map((r) => r.target_id)).toEqual(["g-nora"]);
  });
});

describe("protocol", () => {
  it("answers a recorded initialize, tools/list, and tools/call exchange", async () => {
    const { access } = await connect(alice.id);
    const init = await mcp(access, "initialize", {
      protocolVersion: "2025-06-18",
      capabilities: {},
      clientInfo: { name: "recorded-client", version: "1.0.0" },
    });
    expect(init.status).toBe(200);
    const initBody = (await init.json()) as { jsonrpc: string; result: { protocolVersion: string; serverInfo: unknown; capabilities: unknown } };
    expect(initBody.jsonrpc).toBe("2.0");
    expect(initBody.result.protocolVersion).toBe("2025-06-18");
    expect(initBody.result.serverInfo).toEqual(SERVER_INFO);
    expect(initBody.result.capabilities).toEqual({ tools: { listChanged: false }, prompts: { listChanged: false } });
    // An unknown version gets the newest one the server speaks.
    const newest = (await (await mcp(access, "initialize", { protocolVersion: "1999-01-01" })).json()) as { result: { protocolVersion: string } };
    expect(newest.result.protocolVersion).toBe(PROTOCOL_VERSIONS[0]);
    // The initialized notification gets 202 and no body.
    const note = await serve(
      new Request(`${ORIGIN}/mcp`, {
        method: "POST",
        headers: { authorization: `Bearer ${access}`, "content-type": "application/json", "mcp-protocol-version": "2025-06-18" },
        body: JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }),
      }),
    );
    expect(note.status).toBe(202);
    const list = (await (await mcp(access, "tools/list", {}, "2025-06-18")).json()) as {
      result: { tools: { name: string; inputSchema: { type: string }; annotations: { readOnlyHint: boolean } }[] };
    };
    // Alice's workspace is on the free plan: the bill tools only.
    expect(list.result.tools.map((x) => x.name)).toEqual([...BILL_TOOLS]);
    for (const tool of list.result.tools) {
      expect(tool.inputSchema.type).toBe("object");
      expect(tool.annotations.readOnlyHint).toBe(true);
    }
    const callRes = (await (await mcp(access, "tools/call", { name: "get_vote", arguments: { vote_id: core.voteId } }, "2025-06-18")).json()) as {
      result: { isError: boolean; content: { type: string; text: string }[]; structuredContent: { vote_id: string; source: string; as_of: string | null } };
    };
    expect(callRes.result.isError).toBe(false);
    expect(callRes.result.content[0]!.type).toBe("text");
    expect(JSON.parse(callRes.result.content[0]!.text)).toEqual(callRes.result.structuredContent);
    expect(callRes.result.structuredContent.vote_id).toBe(core.voteId);
    expect(callRes.result.structuredContent.source).toContain(`/votes/${core.voteId}`);
  });

  it("answers a 2025-03-26 batch, and a batch of notifications with 202", async () => {
    const { access } = await connect(alice.id);
    for (const headers of [{}, { "mcp-protocol-version": "2025-03-26" }] as Record<string, string>[]) {
      const res = await serve(
        new Request(`${ORIGIN}/mcp`, {
          method: "POST",
          headers: { authorization: `Bearer ${access}`, "content-type": "application/json", ...headers },
          body: JSON.stringify([
            { jsonrpc: "2.0", id: 1, method: "ping" },
            { jsonrpc: "2.0", method: "notifications/initialized" },
            { jsonrpc: "2.0", id: 2, method: "tools/list" },
          ]),
        }),
      );
      expect(res.status).toBe(200);
      const replies = (await res.json()) as { id: number; result: unknown }[];
      expect(replies.map((r) => r.id)).toEqual([1, 2]);
    }
    const quiet = await serve(
      new Request(`${ORIGIN}/mcp`, {
        method: "POST",
        headers: { authorization: `Bearer ${access}`, "content-type": "application/json" },
        body: JSON.stringify([{ jsonrpc: "2.0", method: "notifications/initialized" }]),
      }),
    );
    expect(quiet.status).toBe(202);
  });

  it("refuses an unsupported protocol version header, GET, and batches on later versions", async () => {
    const { access } = await connect(alice.id);
    expect((await mcp(access, "tools/list", {}, "2024-01-01")).status).toBe(400);
    const get = await serve(new Request(`${ORIGIN}/mcp`, { headers: { authorization: `Bearer ${access}` } }));
    expect(get.status).toBe(405);
    const batch = await serve(
      new Request(`${ORIGIN}/mcp`, {
        method: "POST",
        headers: { authorization: `Bearer ${access}`, "content-type": "application/json", "mcp-protocol-version": "2025-06-18" },
        body: JSON.stringify([{ jsonrpc: "2.0", id: 1, method: "ping" }]),
      }),
    );
    expect(batch.status).toBe(400);
    const unknown = (await (await mcp(access, "resources/list")).json()) as { error: { code: number } };
    expect(unknown.error.code).toBe(-32601);
  });

  it("serves the OAuth discovery documents", async () => {
    const as = await serve(new Request(`${ORIGIN}/.well-known/oauth-authorization-server`));
    expect(as.status).toBe(200);
    const meta = (await as.json()) as Record<string, unknown>;
    expect(meta.authorization_endpoint).toBe(`${ORIGIN}/oauth/authorize`);
    expect(meta.token_endpoint).toBe(`${ORIGIN}/oauth/token`);
    expect(meta.registration_endpoint).toBe(`${ORIGIN}/oauth/register`);
    expect(meta.code_challenge_methods_supported).toContain("S256");
    // RFC 9728: the resource /mcp has its metadata at the path-inserted URL.
    const pr = await serve(new Request(`${ORIGIN}/.well-known/oauth-protected-resource/mcp`));
    expect(pr.status).toBe(200);
    expect(((await pr.json()) as { resource: string }).resource).toBe(`${ORIGIN}/mcp`);
  });
});

describe("gate", () => {
  const req = (over: Partial<Parameters<typeof gate>[0]>) =>
    gate({ pathname: "/mcp", sessionUserId: null, ip: "198.51.100.9", wantsJson: true, origin: ORIGIN, method: "POST", ...over }, memoryLimiter());

  it("sends /mcp without a bearer token a 401 challenge, even with a session", async () => {
    for (const sessionUserId of [null, "user_1"]) {
      const res = await req({ sessionUserId });
      expect(res?.status).toBe(401);
      expect(res?.headers.get("www-authenticate")).toBe(
        `Bearer realm="OAuth", resource_metadata="${ORIGIN}/.well-known/oauth-protected-resource/mcp"`,
      );
    }
  });

  it("passes /mcp with a bearer token, and a CORS preflight, to the token check", async () => {
    expect(await req({ bearer: true })).toBeNull();
    expect(await req({ method: "OPTIONS" })).toBeNull();
  });

  it("holds bearer traffic to the per-IP public limit", async () => {
    const limiter = memoryLimiter();
    const one = { pathname: "/mcp", sessionUserId: null, ip: "198.51.100.10", wantsJson: true, origin: ORIGIN, method: "POST", bearer: true };
    for (let i = 0; i < LIMITS.public.limit; i++) expect(await gate(one, limiter)).toBeNull();
    expect((await gate(one, limiter))?.status).toBe(429);
    expect(await gate({ ...one, ip: "198.51.100.11" }, limiter)).toBeNull();
  });
  it("opens the discovery, token, and registration routes without a session", async () => {
    for (const pathname of [
      "/.well-known/oauth-authorization-server",
      "/.well-known/oauth-protected-resource",
      "/.well-known/oauth-protected-resource/mcp",
      "/oauth/token",
      "/oauth/register",
    ]) {
      expect(await req({ pathname })).toBeNull();
    }
  });

  it("keeps the approval page behind sign-in", async () => {
    const page = await req({ pathname: "/oauth/authorize", wantsJson: false, method: "GET" });
    expect(page?.status).toBe(302);
    expect(page?.headers.get("location")).toBe("http://localhost:3000/sign-in?redirect_url=%2Foauth%2Fauthorize");
    expect(await req({ pathname: "/oauth/authorize", wantsJson: false, method: "GET", sessionUserId: "user_1" })).toBeNull();
  });
});

describe("token exchange", () => {
  it("retries once after a KV write limit, with the same body", async () => {
    const bodies: string[] = [];
    const statuses = [429, 200];
    const res = await exchangeWithRetry(
      new Request(`${ORIGIN}/oauth/token`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: "grant_type=authorization_code&code=abc" }),
      async (r) => {
        bodies.push(await r.text());
        return new Response(null, { status: statuses.shift()! });
      },
      async () => undefined,
    );
    expect(res.status).toBe(200);
    expect(bodies).toEqual(["grant_type=authorization_code&code=abc", "grant_type=authorization_code&code=abc"]);
  });
});
