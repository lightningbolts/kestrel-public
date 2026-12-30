// K-1041 screenshots (decision 0911), in a production build served by next start, signed in through a
// stand-in for Click's Auth server, as K-997's: the bill alert's two new choices, a bill opened from a
// "New lobbying report" alert, and the same link opening the bill at its Lobbying section. Every capture
// fails on "Page not found", an error, a missing element or sideways overflow. Images go to
// ~/kestrel-runs/k1041-shots/. It starts a server and a browser, so it runs only when asked:
// K1041_SHOTS=1.
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag } from "./fixtures";
import { US_ID } from "./shared-fixtures-setup";
import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { readFields, setPosition } from "@/lib/data/positions";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "k1041-shots");
const SHOTS = process.env.K1041_SHOTS === "1";
const t = tag();
const slug = `k1041shot-${t}`;
const sub = `user_Kira_${t}`;
let server: NextServer | null = null;
let auth: Server | null = null;
let browser: Browser | null = null;
let base = "";
let email = "";
let wsId = "";
let bill1 = "";
let event2 = "";
let runId = "";
let waBill = "";
let waSession = "";
let usBill = "";
let usSession = "";
let usEvent = "";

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
  const owner = await makeUser(t, "Kira");
  email = owner.email;
  wsId = await makeWorkspace(owner.id, slug, "K-1041 firm");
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
      const code = `q${String.fromCharCode(97 + ((offset + i) % 26))}`;
      if ((await c.query("select 1 from core.jurisdictions where abbr = $1", [code])).rowCount) continue;
      try {
        await c.query("update core.jurisdictions set kind = 'state', abbr = $2 where id = $1", [core.jurisdictionId, code]);
        abbr = code;
      } catch (error) {
        if ((error as { code?: string }).code !== "23505") throw error;
      }
    }
    if (!abbr) throw new Error("No free two-letter test legislature code.");
    await c.query("update core.sessions set identifier = $2 where jurisdiction_id = $1", [core.jurisdictionId, `k1041-${t}`]);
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
         values ('k1041-shot', $1, 'live', 'succeeded', 'test') returning id`,
        [core.jurisdictionId],
      )
    ).rows[0]!.id;
    // A test seeds its events directly (rule 26 binds the pipeline; K-997's harness does the same).
    const payload = {
      orgs: [
        { orgId: "1", name: "Housing Development Consortium", kind: "report", url: "https://www.pdc.wa.gov/l2-report/1" },
        { orgId: "2", name: "Washington Multi-Family Housing Association", kind: "report", url: "https://www.pdc.wa.gov/l2-report/2" },
        { orgId: "3", name: "Tenants Union of Washington State", kind: "report", url: "https://www.pdc.wa.gov/l2-report/3" },
      ],
      orgIds: ["1", "2", "3", "4", "5"],
      orgCount: 5,
      kinds: ["report"],
      source: "pdc",
      sourceLabel: "Washington Public Disclosure Commission",
      url: "https://www.pdc.wa.gov/l2-report/1",
    };
    // A Washington bill, as in production: only a place whose lobbying source names bills has a
    // Lobbying section (BillLobbying), and lobbying.reported comes only from LDA.gov and the PDC.
    const wa = (await c.query<{ id: string }>("select id from core.jurisdictions where abbr = 'wa'")).rows[0]!.id;
    waSession = (
      await c.query<{ id: string }>(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering) values ($1, $2, $3, 'biennium', true) returning id",
        [wa, `k1041-${t}`, `K-1041 ${t}`],
      )
    ).rows[0]!.id;
    waBill = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at, last_run_id)
         values ($1, $2, 'HB', 1217, 'HB 1217', 'Improving housing stability for tenants', 'in_committee', '\\x00', now(), $3) returning id`,
        [wa, waSession, runId],
      )
    ).rows[0]!.id;
    const k = await c.query<{ id: string }>(
      "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'lobbying.reported', $2) returning id",
      [waBill, `lobbying:2026-12-24-${t}`],
    );
    await c.query(
      `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
       values ($1, $2, 'lobbying.reported', null, now() - interval '1 minute', $3::jsonb, $4)`,
      [k.rows[0]!.id, waBill, JSON.stringify(payload), runId],
    );
    event2 = k.rows[0]!.id;
    // The same news on a tracked bill, sent to the bell: both views of What is new (K-1068).
    const nk = await c.query<{ id: string }>(
      "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'lobbying.reported', $2) returning id",
      [bill1, `lobbying:2026-12-24-${t}`],
    );
    await c.query(
      `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
       values ($1, $2, 'lobbying.reported', null, now() - interval '1 minute', $3::jsonb, $4)`,
      [nk.rows[0]!.id, bill1, JSON.stringify(payload), runId],
    );
    await c.query(
      `with r as (insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
                  values ($1, $2, $3::jsonb, '{lobbying.reported}', 'in_app', 'instant') returning id)
       insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status)
       select $1, r.id, $2, $4, 'in_app', 'sent' from r`,
      [wsId, owner.id, JSON.stringify({ bills: [bill1] }), nk.rows[0]!.id],
    );
    // A federal bill that only registrations name: the alert opens the section at their list.
    usSession = (
      await c.query<{ id: string }>(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering) values ($1, $2, $2, 'congress', true) returning id",
        [US_ID, `k1041-${t}`],
      )
    ).rows[0]!.id;
    usBill = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at, last_run_id)
         values ($1, $2, 'HR', 3633, 'HR 3633', 'Digital Asset Market Clarity Act', 'in_committee', '\\x00', now(), $3) returning id`,
        [US_ID, usSession, runId],
      )
    ).rows[0]!.id;
    const names = ["Coalition for Community Banks and Rural Credit Unions of the Upper Midwest", "Digital Commerce Alliance"];
    const orgs: object[] = [];
    for (const [i, name] of names.entries()) {
      const org = (
        await c.query<{ id: string }>("insert into core.orgs (name, normalized_name) values ($1, $2) returning id", [name, `k1041-${t}-${i}`])
      ).rows[0]!.id;
      const url = `https://lda.gov/filings/public/filing/k1041-${i}/print/`;
      orgs.push({ orgId: org, name, kind: "registration", url });
      await c.query(
        "insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence) values ($1, $2, '2026-10-01', 'registration', $3::jsonb)",
        [org, usBill, JSON.stringify({ source: "lda", filings: [{ filing_uuid: `k1041-${i}`, registrant: "CAPITOL COUNSEL LLC", url, posted: `2026-12-2${3 - i}` }] })],
      );
    }
    const uk = await c.query<{ id: string }>(
      "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'lobbying.reported', $2) returning id",
      [usBill, `lobbying:2026-12-24-${t}`],
    );
    usEvent = uk.rows[0]!.id;
    await c.query(
      `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
       values ($1, $2, 'lobbying.reported', null, now() - interval '1 minute', $3::jsonb, $4)`,
      [usEvent, usBill, JSON.stringify({ orgs, orgIds: [], orgCount: 2, kinds: ["registration"], source: "lda", sourceLabel: "LDA.gov" }), runId],
    );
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
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k1041-local",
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
        await c.query("delete from app.deliveries where workspace_id = $1", [wsId]);
        await c.query("delete from core.bill_events where run_id = $1", [runId]);
        if (waBill) {
          await c.query("delete from core.event_keys where bill_id = $1", [waBill]);
          await c.query("delete from core.bills where id = $1", [waBill]);
          await c.query("delete from core.sessions where id = $1", [waSession]);
        }
        if (usBill) {
          await c.query("delete from core.lobby_bill_links where bill_id = $1", [usBill]);
          await c.query("delete from core.event_keys where bill_id = $1", [usBill]);
          await c.query("delete from core.bills where id = $1", [usBill]);
        }
        if (usSession) await c.query("delete from core.sessions where id = $1", [usSession]);
        await c.query("delete from core.orgs where normalized_name like $1", [`k1041-${t}-%`]);
        await c.query("delete from ingest.runs where id = $1", [runId]);
      } finally {
        await c.end();
      }
    }
  } finally {
    await cleanup(t);
  }
});

const SCENES: { name: string; url: () => string; missing: string; selector: string; prepare?: string }[] = [
  {
    name: "alert-choices",
    url: () => `/w/${slug}/bills/${bill1}`,
    missing: "Committee sign-ins",
    selector: "#alert fieldset label.check",
    // Open "Your alert" and bring the two new choices into view.
    prepare: `(() => { const d = document.querySelector("#alert"); d.open = true; document.querySelector('input[value="testimony.added"]').scrollIntoView({ block: "center" }); return true; })()`,
  },
  {
    name: "alert-settings",
    url: () => `/w/${slug}/settings/alerts`,
    missing: "Committee sign-ins",
    selector: ".alert-rows label.check",
    prepare: `(() => { for (const d of document.querySelectorAll(".alert-details")) d.open = true; [...document.querySelectorAll(".alert-rows label.check")].find((l) => l.textContent.includes("Committee sign-ins")).scrollIntoView({ block: "center" }); return true; })()`,
  },
  {
    name: "new-actions",
    url: () => `/w/${slug}/new`,
    missing: "New lobbying report",
    selector: ".ws-new .t.feed td.col-action",
  },
  {
    name: "new-alerts",
    url: () => `/w/${slug}/new?show=alerts`,
    missing: "New lobbying report",
    selector: ".ws-new .ah-table td.ah-what",
  },
  {
    name: "registration-alert",
    url: () => `/w/${slug}/bills/${usBill}?event=${usEvent}`,
    missing: "New lobbying registration",
    selector: "#from-alert",
  },
  {
    name: "registration-section",
    url: () => `/w/${slug}/bills/${usBill}?event=${usEvent}#lobbying`,
    missing: "Digital Commerce Alliance",
    selector: "#lobbying-registrations td",
    prepare: `(() => { document.querySelector("#lobbying-registrations").scrollIntoView({ block: "center" }); return true; })()`,
  },
  {
    name: "lobbying-alert",
    url: () => `/w/${slug}/bills/${waBill}?event=${event2}`,
    missing: "New lobbying report",
    selector: "#from-alert",
  },
  {
    name: "lobbying-section",
    url: () => `/w/${slug}/bills/${waBill}?event=${event2}#lobbying`,
    missing: "Lobbying",
    selector: "#lobbying h2",
  },
];

describe.skipIf(!SHOTS)("K-1041 screenshots at four widths, light and dark", () => {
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
            await b().send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(), url: base });
            // Each visit is a fresh reader look, so the alert's box stays on screen. The page before it
            // marks its bill seen as it is left, so it is left first.
            await b().send("Page.navigate", { url: "about:blank" });
            await new Promise((r) => setTimeout(r, 300));
            const c = await admin();
            try {
              await c.query("delete from app.seen_marks where workspace_id = $1", [wsId]);
            } finally {
              await c.end();
            }
            // The app's own rate limit counts these visits: wait out its minute, as a reader is told to.
            const LIMITED = `document.body.innerText.startsWith("Too many requests")`;
            for (let visit = 0; visit < 3; visit++) {
              await b().open(`${base}${scene.url()}`, { width, theme, reduceMotion: true });
              await b().until(`${LIMITED} || document.querySelector(${JSON.stringify(scene.selector)})`, 20_000).catch(() => undefined);
              if (!(await b().evaluate<boolean>(LIMITED))) break;
              await new Promise((r) => setTimeout(r, 61_000));
              // The same address with a #section would not load again from here.
              await b().send("Page.navigate", { url: "about:blank" });
              await new Promise((r) => setTimeout(r, 300));
            }
            await b().until(
              `[...document.querySelectorAll(${JSON.stringify(scene.selector)})].some((e) => (e.textContent || "").includes(${JSON.stringify(scene.missing)}))`,
              20_000,
            ).catch(async (error: Error) => {
              const at = await b().evaluate<string>("location.href + ' ' + document.body.innerText.slice(0, 600)");
              throw new Error(`${scene.name} ${width} ${theme}: ${error.message}\n${at}`);
            });
            if (scene.prepare) await b().evaluate(scene.prepare);
            await new Promise((r) => setTimeout(r, 500));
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
              const link = true;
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
            expect(seen.path, `${label}: wrong page`).toBe(scene.url().split("#")[0]);
            expect(seen.error, `${label}: error on the page`).toBe("");
            expect(seen.overflow, `${label}: sideways overflow`).toBeLessThanOrEqual(0);
            expect(seen.visible, `${label}: missing visible ${scene.missing}`).toBe(true);
            expect(exceptions, `${label}: uncaught exception`).toEqual([]);
            const data = await b().screenshot();
            writeFileSync(join(SHOT_DIR, `${scene.name}-${width}-${theme}.png`), Buffer.from(data, "base64"));
          }
        }
      }
    } finally {
      off();
    }
  }, 900_000);
});
