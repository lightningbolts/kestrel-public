// K-395 Done when: the assistant approval page shows a Codex-style request (loopback redirect,
// PKCE, and an RFC 8707 resource parameter) as a Connect page, and a refused request names the
// OAuth check that failed instead of a bare "not valid".
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/auth", () => ({ currentUserId: async () => "user_k395" }));
vi.mock("@/lib/mcp/server", async (load) => ({ ...(await load<typeof import("@/lib/mcp/server")>()), userTier: async () => "public" }));

const { GET } = await import("@/app/oauth/authorize/route");
const { memoryMcpLimiter, SCOPE, serveOAuth } = await import("@/lib/mcp/oauth");

const ORIGIN = "http://localhost:3000";
const REDIRECT = "http://127.0.0.1:64356/callback";

async function register(): Promise<string> {
  const reg = await serveOAuth(
    new Request(`${ORIGIN}/oauth/register`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        client_name: "Codex",
        redirect_uris: [REDIRECT],
        grant_types: ["authorization_code", "refresh_token"],
        response_types: ["code"],
        token_endpoint_auth_method: "none",
      }),
    }),
    { limiter: memoryMcpLimiter() },
  );
  expect(reg.status).toBe(201);
  return ((await reg.json()) as { client_id: string }).client_id;
}

function authorize(params: Record<string, string>): Promise<Response> {
  const q = new URLSearchParams({
    response_type: "code",
    redirect_uri: REDIRECT,
    state: "s1",
    code_challenge: "Km7GA1SYQou_xTsSBJ7kqlCD8It9RQe3WtSIEHeo5vs",
    code_challenge_method: "S256",
    scope: SCOPE,
    resource: `${ORIGIN}/mcp`,
    ...params,
  });
  return GET(new Request(`${ORIGIN}/oauth/authorize?${q}`));
}

describe("approval page", () => {
  it("shows a Codex-style request with a resource parameter as a Connect page", async () => {
    const res = await authorize({ client_id: await register() });
    const html = await res.text();
    expect(res.status, html).toBe(200);
    expect(html).toContain("Connect Codex to Kestrel?");
    expect(html).toContain("127.0.0.1");
  });

  it("names the failed check when it refuses a request", async () => {
    const res = await authorize({ client_id: "no-such-client" });
    expect(res.status).toBe(400);
    expect(await res.text()).toContain("Reason: <code>invalid_request: Invalid client_id</code>");
  });

  it("names a resource the server does not serve", async () => {
    const res = await authorize({ client_id: await register(), resource: "https://elsewhere.example/mcp" });
    expect(res.status).toBe(400);
    expect(await res.text()).toContain("invalid_target");
  });
});
