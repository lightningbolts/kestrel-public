// Invitations whose email went out stay valid when a later address in the same batch fails.
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace } from "@/lib/db";
import { invite } from "@/lib/data/members";
import { admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";

const t = tag();
const slug = `invite-${t}`;
let owner: { id: string };

beforeAll(async () => {
  owner = await makeUser(t, "Iris");
  await makeWorkspace(owner.id, slug, "Invite test firm");
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

afterAll(async () => cleanup(t));

describe("invite", () => {
  it("keeps the invitations already emailed when a later email fails", async () => {
    const good = `good-${t}@k09.test`;
    const bad = `bad-${t}@k09.test`;
    vi.stubEnv("EMAIL_DRIVER", "resend");
    vi.stubEnv("RESEND_API_KEY", "re_test_key");
    vi.stubEnv("EMAIL_FROM", "Kestrel <alerts@kestrel.test>");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: { body: string }) =>
        JSON.parse(init.body).to[0] === bad ? new Response("", { status: 422 }) : new Response("{}"),
      ),
    );

    const result = await inWorkspace(owner.id, slug, (tx) =>
      invite(tx, { addresses: `${good}, ${bad}`, role: "viewer", clientId: null, note: null }),
    );

    expect(result.sent).toEqual([good]);
    expect(result.failed).toEqual([{ email: bad, reason: "The email did not send; try again" }]);
    const c = await admin();
    try {
      const { rows } = await c.query<{ email: string }>(
        `select i.email from app.invitations i join app.workspaces w on w.id = i.workspace_id
          where w.slug = $1 order by 1`,
        [slug],
      );
      expect(rows.map((r) => r.email)).toEqual([good]);
    } finally {
      await c.end();
    }
  });
});
