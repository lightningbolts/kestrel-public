import { useEffect, useState } from "preact/hooks";
import { Notes, Section } from "../components/Section";
import { SeqPlayer, type Actor, type Step } from "../components/SeqPlayer";

const readActors: Actor[] = [
  { id: "b", label: "Browser", g: "ppl" },
  { id: "w", label: "worker.ts\nedge cache", g: "cf" },
  { id: "mw", label: "Middleware\ngate()", g: "cf" },
  { id: "h", label: "Page or\nroute handler", g: "cf" },
  { id: "hd", label: "Hyperdrive", g: "cf" },
  { id: "pg", label: "Postgres", g: "store" },
];
const readSteps: Step[] = [
  { from: "b", to: "w", msg: "GET /wa/bills/hb-1000" },
  { from: "w", to: "w", msg: "anonymous public page? check edge cache", note: <>Key: URL plus deploy version. A hit (under 60 s old) returns here, and nothing below runs.</> },
  { from: "w", to: "mw", msg: "miss: OpenNext → Next.js" },
  { from: "mw", to: "mw", msg: "refresh session; public()? rate limit", note: <>A private route without a session gets 401. Limits: 120/min per IP on public paths, 300/min per signed-in user.</> },
  { from: "mw", to: "h", msg: "render" },
  { from: "h", to: "h", msg: "sharedRead: fresh in data cache?", note: <>Fresh for 300 s, then served stale while it refreshes (1 h untagged, 24 h tagged).</> },
  { from: "h", to: "hd", msg: "readPublic(): BEGIN READ ONLY" },
  { from: "hd", to: "pg", msg: "pooled connection; statement_timeout 5 s" },
  { from: "pg", to: "h", msg: "rows from precomputed tables", reply: true },
  { from: "h", to: "b", msg: "HTML; edge stores it for 60 s", reply: true },
];

const wsActors: Actor[] = [
  { id: "m", label: "Member", g: "ppl" },
  { id: "r", label: "Route\nhandler", g: "cf" },
  { id: "db", label: "lib/db\ninWorkspace()", g: "cf" },
  { id: "pg", label: "Postgres\nRLS", g: "store" },
];
const wsSteps: Step[] = [
  { from: "m", to: "r", msg: "POST position: support, client Acme" },
  { from: "r", to: "r", msg: "session required; rate limit" },
  { from: "r", to: "db", msg: "inWorkspace(user, workspace, fn)" },
  { from: "db", to: "pg", msg: "BEGIN; set_config('app.user_id', id, true)", note: <>The third argument <code>true</code> makes it transaction-local. CI fails on a session-level call.</> },
  { from: "db", to: "pg", msg: "INSERT … with workspace_id (app filter)", note: <>Check one: the helper always scopes by the workspace from the session.</> },
  { from: "pg", to: "pg", msg: "RLS policy check", note: <>Check two: the policy on every app table compares workspace_id with app.memberships for current_setting('app.user_id'). No login role owns a table, so RLS cannot be bypassed by ownership.</> },
  { from: "db", to: "pg", msg: "tx.audit() → app.audit_log", note: <>The web role may insert into the audit log but never update or delete it.</> },
  { from: "db", to: "pg", msg: "COMMIT: the setting ends with the transaction" },
  { from: "r", to: "m", msg: "saved", reply: true },
];

function PooledLeakDemo() {
  const [local, setLocal] = useState(true);
  const [shown, setShown] = useState(0);
  const lines: { t: string; c?: string }[] = [
    { t: "-- one pooled connection (#7), reused by Hyperdrive", c: "c" },
    { t: "-- request 1: Ana, member of the Acme workspace", c: "c" },
    { t: "BEGIN;" },
    { t: `-- set_config: app.user_id = 'ana', is_local = ${local}` },
    { t: "select * from app.notes;   → 3 Acme notes (RLS: Ana is a member)", c: "good" },
    { t: "COMMIT;" },
    { t: local ? "-- app.user_id resets to '' with the transaction" : "-- app.user_id is STILL 'ana' on connection #7", c: local ? "good" : "leak" },
    { t: "-- request 2: a public read on the same connection, no user", c: "c" },
    { t: "BEGIN READ ONLY;" },
    { t: "select * from app.notes;" },
    { t: local ? "→ 0 rows: no user, so RLS shows nothing" : "→ 3 Acme notes: LEAKED to an anonymous request", c: local ? "good" : "leak" },
  ];
  useEffect(() => {
    if (shown >= lines.length) return;
    const t = setTimeout(() => setShown((s) => s + 1), 350);
    return () => clearTimeout(t);
  }, [shown, local]);
  return (
    <div class="demo">
      <div class="seg">
        <button class={local ? "on" : ""} onClick={() => (setLocal(true), setShown(0))}>
          Transaction-local: is_local = true
        </button>
        <button class={!local ? "on" : ""} onClick={() => (setLocal(false), setShown(0))}>
          Session-level: is_local = false
        </button>
      </div>
      <div class="conn" aria-live="polite">
        {lines.slice(0, shown).map((l, i) => (
          <div key={i} class={l.c}>
            {l.t}
          </div>
        ))}
      </div>
      <p class="small muted">The pooled-RLS test runs exactly this: two users' requests on one connection, and the second must never see the first user's rows.</p>
    </div>
  );
}

const caches: [string, string, string, string][] = [
  ["Edge HTML", "Workers Cache API", "60 s, anonymous public pages only", "Deploy version in the key"],
  ["Shared data (sharedRead)", "Next data cache in R2, tags in D1", "300 s fresh; stale-while-revalidate 1 h, or 24 h when tagged", "revalidateTag('bill:<id>') from the signed purge"],
  ["Public API responses", "cache-control", "e.g. 60 s for the bill graph API", "TTL"],
  ["Workspace data", "never cached", "", ""],
];

export function WebApp() {
  return (
    <Section
      id="web"
      n={9}
      title="The web app"
      lead="Next.js through OpenNext on Cloudflare Workers: 80 pages, 53 API routes, 74 public routes. Every other route requires a session, and every query goes through one helper."
    >
      <h3>A public page request</h3>
      <SeqPlayer title="Public request lifecycle" actors={readActors} steps={readSteps} w={1000} />
      <h3>A workspace write: two checks, not one</h3>
      <SeqPlayer title="Workspace write" actors={wsActors} steps={wsSteps} w={900} />
      <h3>Why set_config must be transaction-local</h3>
      <PooledLeakDemo />
      <h3>Caching layers</h3>
      <table>
        <thead>
          <tr><th>Layer</th><th>Where</th><th>Lifetime</th><th>Invalidation</th></tr>
        </thead>
        <tbody>
          {caches.map(([a, b, c, d]) => (
            <tr key={a}><td>{a}</td><td class="small">{b}</td><td class="small">{c}</td><td class="small">{d}</td></tr>
          ))}
        </tbody>
      </table>
      <div class="cards">
        <div class="card"><h4>Workspaces</h4><p>Roles owner, admin, editor, guest. A client guest sees only their client's shared records. Every change writes the append-only audit log.</p></div>
        <div class="card"><h4>Billing</h4><p>The Stripe webhook is the only writer of a plan. It stores the event id in the same transaction as its effect, so a replay changes nothing.</p></div>
        <div class="card"><h4>Search</h4><p>websearch_to_tsquery over titles; ts_headline over text chunks; pg_trgm for names; PostGIS point-in-polygon for "my legislators" (the address is never stored).</p></div>
        <div class="card"><h4>AI</h4><p>Ask Kestrel and MCP need a signed-in user and a per-user daily limit; MCP uses OAuth grants kept in KV.</p></div>
      </div>
      <Notes>
        <ul>
          <li>"Multi-tenancy is defended twice: Postgres row-level security and an app-level workspace filter in one shared helper."</li>
          <li>"The subtle bug class is connection pooling. A session-level setting would follow the connection to the next user, so the user id is set per transaction and CI rejects anything else."</li>
          <li>"The edge cache key includes the deploy version, so a deploy can never serve stale HTML from the old build."</li>
        </ul>
      </Notes>
    </Section>
  );
}
