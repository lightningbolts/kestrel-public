// K-441 (decision 0499): the workspace defects the owner found on 2026-12-03, read from the app's
// real render path. A production build (shared with the other build tests through k433-next.ts) is
// served by `next start` against this run's database, signed in through a local stand-in for
// Click's Auth server that answers for three test accounts:
//
// - an owner at a company domain, whose Firm workspace's settings offer domain joining and name the
//   Firm plan (defects 3 and 4);
// - an owner at gmail.com, whose settings say gmail.com cannot be used and show no check box (3);
// - a signed-in outsider, who is a member of neither workspace.
//
// An unknown path under a workspace answers 404 inside the workspace frame for a member, and the
// plain 404 with nothing from the workspace for the outsider (defect 5; AGENTS.md rules 15 and 16).
import { createServer, type Server } from "node:http";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { signIn } from "@/lib/db";
import { admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";
import { startNext, type NextServer } from "./k433-next";

const t = tag();
const NAME = `Quillfeather Advocacy ${t}`;
const SLUG = `quill-${t}`;
const GMAIL_SLUG = `gmailws-${t}`;
const GMAIL = `k441-${t}@gmail.com`;

let server: NextServer | null = null;
let auth: Server | null = null;
let base = "";
let visit = 0;
/** Click account id to the email the stand-in reports for it, verified. */
const accounts = new Map<string, string>();

/** A session cookie for a Click account: a token the stand-in reads back (never verified locally). */
function cookieFor(sub: string): string {
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const exp = Math.floor(Date.now() / 1000) + 3600;
  const email = accounts.get(sub)!;
  const token = `${b64({ alg: "HS256", typ: "JWT" })}.${b64({ sub, email, exp, aud: "authenticated", role: "authenticated" })}.c2ln`;
  const session = { access_token: token, refresh_token: "r", expires_at: exp, expires_in: 3600, token_type: "bearer", user: { id: sub, email } };
  return `sb-localhost-auth-token=base64-${Buffer.from(JSON.stringify(session)).toString("base64url")}`;
}

async function load(path: string, sub: string) {
  visit += 1;
  const res = await fetch(base + path, {
    redirect: "manual",
    headers: { cookie: cookieFor(sub), "x-forwarded-for": `10.44.${(visit >> 8) & 255}.${visit & 255}` },
  });
  const html = await res.text();
  return { status: res.status, html, body: html.replace(/<script\b[\s\S]*?<\/script>/gi, "") };
}

const subs = { owner: `user_Owner_${t}`, gmail: `user_gmail_${t}`, outsider: `user_Outsider_${t}` };

beforeAll(async () => {
  // The stand-in for Click's Auth server: GET /auth/v1/user answers for a known account's token.
  auth = createServer((req, res) => {
    const token = (req.headers.authorization ?? "").replace(/^Bearer /, "");
    let sub = "";
    try {
      sub = JSON.parse(Buffer.from(token.split(".")[1] ?? "", "base64url").toString()).sub ?? "";
    } catch {
      sub = "";
    }
    const email = accounts.get(sub);
    res.setHeader("content-type", "application/json");
    if (req.url?.startsWith("/auth/v1/user") && email) {
      res.end(
        JSON.stringify({
          id: sub,
          aud: "authenticated",
          role: "authenticated",
          email,
          email_confirmed_at: "2026-01-01T00:00:00Z",
          user_metadata: {},
          app_metadata: {},
        }),
      );
      return;
    }
    res.statusCode = 401;
    res.end(JSON.stringify({ error: "unknown session" }));
  });
  // Listening on every address, so "localhost" reaches it over IPv4 or IPv6.
  await new Promise<void>((r) => auth!.listen(0, r));
  const port = (auth.address() as { port: number }).port;

  const owner = await makeUser(t, "Owner");
  const outsider = await makeUser(t, "Outsider");
  const gmailId = (await signIn(subs.gmail, { email: GMAIL, name: `Gmail ${t}` }))!;
  accounts.set(subs.owner, owner.email);
  accounts.set(subs.outsider, outsider.email);
  accounts.set(subs.gmail, GMAIL);
  await makeWorkspace(owner.id, SLUG, NAME);
  await makeWorkspace(gmailId, GMAIL_SLUG, `Gmail workspace ${t}`);
  const c = await admin();
  try {
    // Only Stripe's webhook sets a plan in real use (AGENTS.md rule 20); the fixture sets it directly.
    await c.query("update app.workspaces set plan = 'firm' where slug in ($1, $2)", [SLUG, GMAIL_SLUG]);
  } finally {
    await c.end();
  }

  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!, {
    CLICK_SUPABASE_URL: `http://localhost:${port}`,
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k441-local",
  });
  base = server.base;
}, 900_000);

afterAll(async () => {
  server?.stop();
  auth?.close();
  await cleanup(t);
  const c = await admin();
  try {
    await c.query("delete from app.users where email = $1", [GMAIL]);
  } catch {
    // An audit row may still name the account; the tagged address never collides with another run.
  } finally {
    await c.end();
  }
});

describe("join by email domain on a Firm workspace's settings", () => {
  it("names the workspace's own plan, Firm, and offers the check box for a company domain", async () => {
    const page = await load(`/w/${SLUG}/settings`, subs.owner);
    expect(page.status).toBe(200);
    expect(page.body).toContain("Firm plan. Your role: Owner.");
    expect(page.body).toContain("each person who joins takes a seat on the Firm plan.");
    expect(page.body).not.toContain("takes a seat on the Team plan");
    expect(page.body).not.toContain("plan plan");
    expect(page.body).toContain(`Allow anyone with a verified @k09.test email to join without an invitation`);
    expect(page.body).toMatch(/<input[^>]*name="on"/);
  });

  it("for gmail.com shows only the sentence that it cannot be used: no check box and no Save", async () => {
    const page = await load(`/w/${GMAIL_SLUG}/settings`, subs.gmail);
    expect(page.status).toBe(200);
    expect(page.body).toContain("gmail.com is a public email service and cannot be used here.");
    expect(page.body).not.toContain("Allow anyone with a verified @gmail.com email");
    expect(page.body).not.toMatch(/<input[^>]*name="on"/);
    const section = page.body.slice(page.body.indexOf('id="domain"'), page.body.indexOf('id="clients"'));
    expect(section).not.toContain(">Save<");
  });
});

describe("an unknown path under a workspace", () => {
  it.each([`/w/${SLUG}/lists`, `/w/${SLUG}/no-such-folder/at/all`])(
    "%s answers 404 inside the workspace frame for a member",
    async (path) => {
      const page = await load(path, subs.owner);
      expect(page.status).toBe(404);
      expect(page.body).toContain('class="ws-bar"');
      expect(page.body).toContain('aria-label="Workspace folders"');
      expect(page.body).toContain(`<div class="ws-name">${NAME}</div>`);
      expect(page.body).toContain("Page not found");
      expect(page.body).toContain("Go to your workspaces");
    },
  );

  it.each([`/w/${SLUG}/lists`, `/w/${SLUG}/no-such-folder`, `/w/${SLUG}`])(
    "%s answers the plain 404 to a non-member, with nothing from the workspace in the HTML",
    async (path) => {
      const page = await load(path, subs.outsider);
      expect(page.status).toBe(404);
      expect(page.html).not.toContain(NAME);
      expect(page.html).not.toContain("Workspace folders");
      expect(page.html).not.toContain('class="ws-bar"');
    },
  );
});
