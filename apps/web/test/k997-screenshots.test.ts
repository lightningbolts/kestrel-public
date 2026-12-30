// K-997 screenshots in a production build served by next start, signed in through a stand-in for
// Click's Auth server: the public bill page head (with the visible Save label), an untracked bill
// opened from an alert, and a tracked bill with a next step. Every capture fails on "Page not
// found", an error, a missing element or sideways overflow. Images go to
// ~/kestrel-runs/prs/K-997-screenshots/. It starts a server and a browser, so it runs only when asked:
// K997_SHOTS=1. The other k997 tests cover the behavior on every run.
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag } from "./fixtures";
import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { readFields, setPosition } from "@/lib/data/positions";
import { COPY } from "@/lib/alertEventCopy";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "prs", "K-997-screenshots");
const SHOTS = process.env.K997_SHOTS === "1";
const t = tag();
const slug = `k997shot-${t}`;
const sub = `user_Kira_${t}`;
let server: NextServer | null = null;
let auth: Server | null = null;
let browser: Browser | null = null;
let base = "";
let email = "";
let wsId = "";
let bill1 = "";
let bill2 = "";
let event2 = "";
let publicPath = "";
let runId = "";

function sessionCookie(): string {
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const exp = Math.floor(Date.now() / 1000) + 3600;
  const token = `${b64({ alg: "HS256", typ: "JWT" })}.${b64({ sub, email, exp, aud: "authenticated", role: "authenticated" })}.c2ln`;
  const session = { access_token: token, refresh_token: "r", expires_at: exp, expires_in: 3600, token_type: "bearer", user: { id: sub, email } };
  return `base64-${Buffer.from(JSON.stringify(session)).toString("base64url")}`;
}

const b = () => browser!;

beforeAll(async () => {
  if (!SHOTS) return;
  const core = await makeCore(t);
  bill1 = core.bills[0]!.id;
  bill2 = core.bills[1]!.id;
  const owner = await makeUser(t, "Kira");
  email = owner.email;
  wsId = await makeWorkspace(owner.id, slug, "K-997 firm");
  await inWorkspace(owner.id, slug, async (tx) => {
    const list = await createList(tx, "Watchlist", null);
    await addBills(tx, list, core.jurisdictionId, "HB 1");
    await setPosition(tx, bill1, null, readFields({ grade: "support", reason: "Help tenants" })!);
  });
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where id = $1", [wsId]);
    // A state code no other file uses, as in K-964, so the public bill page renders.
    const offset = parseInt(t, 16) % 26;
    let abbr = "";
    for (let i = 0; i < 26 && !abbr; i++) {
      const code = `z${String.fromCharCode(97 + ((offset + i) % 26))}`;
      if (code === "zz") continue; // Other tests ask for "zz" as a legislature that does not exist.
      if ((await c.query("select 1 from core.jurisdictions where abbr = $1", [code])).rowCount) continue;
      try {
        await c.query("update core.jurisdictions set kind = 'state', abbr = $2 where id = $1", [core.jurisdictionId, code]);
        abbr = code;
      } catch (error) {
        if ((error as { code?: string }).code !== "23505") throw error;
      }
    }
    if (!abbr) throw new Error("No free two-letter test legislature code.");
    await c.query("update core.sessions set identifier = $2 where jurisdiction_id = $1", [core.jurisdictionId, `k997-${t}`]);
    await c.query("update app.memberships set joined_at = now() - interval '2 days' where workspace_id = $1", [wsId]);
    await c.query("update app.watchlist_items set added_at = now() - interval '1 day' where workspace_id = $1", [wsId]);
    // The position is now on an older version than the newest live one: the tracked bill's next step.
    await c.query(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'v2', 'Substitute', 2, 'https://example.test/hb1-v2.pdf')`,
      [bill1],
    );
    runId = (
      await c.query<{ id: string }>(
        `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
         values ('k997-shot', $1, 'live', 'succeeded', 'test') returning id`,
        [core.jurisdictionId],
      )
    ).rows[0]!.id;
    const addEvent = async (billId: string, key: string, description: string) => {
      const k = await c.query<{ id: string }>(
        "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id",
        [billId, `k997-shot-${t}-${key}`],
      );
      await c.query(
        `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
         values ($1, $2, 'action.added', '2027-02-20', now() - interval '1 minute', $3::jsonb, $4)`,
        [k.rows[0]!.id, billId, JSON.stringify({ description }), runId],
      );
      return k.rows[0]!.id;
    };
    await addEvent(bill1, "one", "Third reading, passed.");
    event2 = await addEvent(bill2, "two", "First reading, referred to Housing.");
    publicPath = (
      await c.query<{ path: string }>(
        `select '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as path
           from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id join core.sessions s on s.id = b.session_id
          where b.id = $1`,
        [bill1],
      )
    ).rows[0]!.path;
  } finally {
    await c.end();
  }

  auth = createServer((req, res) => {
    res.setHeader("content-type", "application/json");
    if (req.url?.startsWith("/auth/v1/user")) {
      return res.end(JSON.stringify({ id: sub, aud: "authenticated", role: "authenticated", email, email_confirmed_at: "2026-01-01T00:00:00Z", user_metadata: {}, app_metadata: {} }));
    }
    res.statusCode = 401;
    res.end("{}");
  });
  await new Promise<void>((r) => auth!.listen(0, r));
  const port = (auth.address() as { port: number }).port;
  rmSync(fileURLToPath(new URL("../.next/cache/fetch-cache", import.meta.url)), { recursive: true, force: true });
  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!, {
    CLICK_SUPABASE_URL: `http://localhost:${port}`,
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k997-local",
  });
  base = server.base;
  browser = await launch();
  rmSync(SHOT_DIR, { recursive: true, force: true });
  mkdirSync(SHOT_DIR, { recursive: true });
}, 900_000);

afterAll(async () => {
  if (!SHOTS) return;
  try {
    browser?.close();
    server?.stop();
    auth?.close();
    if (runId) {
      const c = await admin();
      try {
        await c.query("delete from core.bill_events where run_id = $1", [runId]);
        await c.query("delete from ingest.runs where id = $1", [runId]);
      } finally {
        await c.end();
      }
    }
  } finally {
    await cleanup(t);
  }
});

const SCENES: { name: string; url: () => string; signedIn: boolean; missing: string; selector: string }[] = [
  {
    name: "public-head",
    url: () => publicPath,
    signedIn: false,
    missing: COPY.saveButton,
    selector: "button.js-only",
  },
  {
    name: "untracked-from-alert",
    url: () => `/w/${slug}/bills/${bill2}?event=${event2}`,
    signedIn: true,
    missing: COPY.alertHeading,
    selector: "#from-alert h2",
  },
  {
    name: "tracked-next-step",
    url: () => `/w/${slug}/bills/${bill1}`,
    signedIn: true,
    missing: COPY.reviewPosition,
    selector: "#since-last-visit .since-next a",
  },
];

describe.skipIf(!SHOTS)("K-997 screenshots at four widths, light and dark", () => {
  it("captures every scene and fails on a missing element, an error or overflow", async () => {
    const exceptions: string[] = [];
    await b().send("Runtime.enable");
    const off = b().on("Runtime.exceptionThrown", (p) => {
      const d = p.exceptionDetails as { text?: string; exception?: { description?: string } } | undefined;
      exceptions.push(d?.exception?.description ?? d?.text ?? "uncaught exception");
    });
    try {
      for (const scene of SCENES) {
        for (const theme of ["light", "dark"] as const) {
          for (const width of [320, 375, 768, 1440]) {
            exceptions.length = 0;
            if (scene.signedIn) {
              await b().send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(), url: base });
              // Each visit is a fresh reader look at the tracked bill so its new box and next step stay on screen.
              const c = await admin();
              try {
                await c.query("delete from app.seen_marks where workspace_id = $1", [wsId]);
              } finally {
                await c.end();
              }
            } else {
              await b().send("Network.clearBrowserCookies");
            }
            await b().open(`${base}${scene.url()}`, { width, theme, reduceMotion: true });
            await b().until(
              `[...document.querySelectorAll(${JSON.stringify(scene.selector)})].some((e) => (e.textContent || "").includes(${JSON.stringify(scene.missing)}))`,
              20_000,
            );
            const seen = await b().evaluate<{
              status: number;
              path: string;
              error: string;
              overflow: number;
              visible: boolean;
              link: boolean;
            }>(`(() => {
              const nav = performance.getEntriesByType("navigation")[0];
              const text = document.body ? document.body.innerText : "";
              const needle = [...document.querySelectorAll(${JSON.stringify(scene.selector)})].find((e) => (e.textContent || "").includes(${JSON.stringify(scene.missing)}));
              const r = needle ? needle.getBoundingClientRect() : null;
              const link = [...document.querySelectorAll("#since-last-visit .since-next a, #from-alert .since-next a")]
                .some((e) => /^#(positions|hearings)$/.test(e.getAttribute("href") || "") && document.querySelector(e.getAttribute("href")));
              const error = /Page not found|Application error|Something went wrong|Internal Server Error/i.test(text) ? text.slice(0, 200) : "";
              return {
                status: nav ? nav.responseStatus : 0,
                path: location.pathname + location.search,
                error,
                overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                visible: Boolean(r && r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= innerHeight),
                link,
              };
            })()`);
            const label = `${scene.name} ${width} ${theme}`;
            expect(seen.status, `${label}: response status`).toBe(200);
            expect(seen.path, `${label}: wrong page`).toBe(scene.url());
            expect(seen.error, `${label}: error on the page`).toBe("");
            expect(seen.overflow, `${label}: sideways overflow`).toBeLessThanOrEqual(0);
            expect(seen.visible, `${label}: missing visible ${scene.missing}`).toBe(true);
            if (scene.name === "tracked-next-step") expect(seen.link, `${label}: next step target`).toBe(true);
            expect(exceptions, `${label}: uncaught exception`).toEqual([]);
            const data = await b().screenshot();
            writeFileSync(join(SHOT_DIR, `${scene.name}-${width}-${theme}.png`), Buffer.from(data, "base64"));
          }
        }
      }
    } finally {
      off();
    }
  }, 600_000);
});
