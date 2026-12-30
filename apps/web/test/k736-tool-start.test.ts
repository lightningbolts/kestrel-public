// K-736: the tool route's start response now carries the on-device tool list, so the browser has
// one source of truth for tool names and schemas. `turn` is unchanged and the k735 route test still
// passes. The list is the on-device subset: no run_code and no workspace insight tools.
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { toolDefsFor } from "@/lib/assistant/tools";
import { admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const { POST: toolPost } = await import("@/app/api/assistant/tool/route");

const t = tag();
let user: { id: string; email: string };

function startRequest(): Request {
  return new Request("http://localhost/api/assistant/tool", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ start: true }),
  });
}

beforeAll(async () => {
  user = await makeUser(t, "Nia");
  const workspace = await makeWorkspace(user.id, `on-device-${t}`, "On-device firm");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where id = $1", [workspace]);
  } finally {
    await c.end();
  }
});

afterEach(() => {
  session.userId = null;
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

afterAll(async () => {
  await cleanup(t);
});

describe("POST /api/assistant/tool {start: true}", () => {
  it("returns the turn id and the on-device tool list", async () => {
    session.userId = user.id;
    const res = await toolPost(startRequest());
    expect(res.status).toBe(200);
    const body = (await res.json()) as {
      turn: string;
      tools: { name: string; description: string; inputSchema: Record<string, unknown> }[];
    };
    expect(body.turn).toMatch(/^[0-9a-f]{32}$/);
    expect(body.tools).toEqual(
      // Decision 0755 (K-837): a signed-in, non-guest reader's start list includes the list card.
      toolDefsFor("team", true, false, true).map(({ name, description, inputSchema }) => ({ name, description, inputSchema })),
    );
    const names = body.tools.map((tool) => tool.name);
    expect(names).toContain("find_bills");
    expect(names).toContain("query");
    expect(names).toContain("find_lobbying");
    expect(names).toContain("recent_events");
    expect(names).not.toContain("run_code");
    for (const insight of ["get_workspace_insights", "get_workspace_trends", "list_workspaces"]) {
      expect(names, insight).not.toContain(insight);
    }
  });

  it("still answers 401 without a session", async () => {
    session.userId = null;
    expect((await toolPost(startRequest())).status).toBe(401);
  });
});
