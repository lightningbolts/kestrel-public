// K-454: the assistant approval page wears the site's look (its own stylesheet, the pill buttons,
// Connect as the primary button) instead of the browser's unstyled defaults.
import { BRAND_MARK_SVG } from "@/lib/brandMark";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/auth", () => ({ currentUserId: async () => "user_k454" }));
vi.mock("@/lib/mcp/server", async (load) => ({ ...(await load<typeof import("@/lib/mcp/server")>()), userTier: async () => "public" }));

const { GET } = await import("@/app/oauth/authorize/route");
const { memoryMcpLimiter, SCOPE, serveOAuth } = await import("@/lib/mcp/oauth");

const ORIGIN = "http://localhost:3000";
const REDIRECT = "http://127.0.0.1:64356/callback";

async function connectPage(): Promise<string> {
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
  const clientId = ((await reg.json()) as { client_id: string }).client_id;
  const q = new URLSearchParams({
    response_type: "code",
    client_id: clientId,
    redirect_uri: REDIRECT,
    state: "s1",
    code_challenge: "Km7GA1SYQou_xTsSBJ7kqlCD8It9RQe3WtSIEHeo5vs",
    code_challenge_method: "S256",
    scope: SCOPE,
    resource: `${ORIGIN}/mcp`,
  });
  const res = await GET(new Request(`${ORIGIN}/oauth/authorize?${q}`));
  expect(res.status).toBe(200);
  return res.text();
}

describe("approval page look", () => {
  it("carries the site's stylesheet and no inline styles", async () => {
    const html = await connectPage();
    expect(html).toMatch(/<style>[^<]*--navy:#1f3d61[^<]*<\/style>/);
    expect(html).not.toContain('style="');
    expect(html).toContain(`<p class="brand">${BRAND_MARK_SVG}Kestrel</p>`);
  });

  it("makes Connect the primary button and keeps Cancel plain", async () => {
    const html = await connectPage();
    expect(html).toContain('<button type="submit" name="decision" value="connect" class="primary">Connect</button>');
    expect(html).toContain('<button type="submit" name="decision" value="cancel">Cancel</button>');
    expect(html).toContain('<p class="warn">');
  });
});
