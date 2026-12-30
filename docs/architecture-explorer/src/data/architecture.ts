import type { Flow, GEdge, GNode, GZone } from "../components/Graph";

export const ARCH_W = 1200;
export const ARCH_H = 630;

export const archZones: GZone[] = [
  { x: 10, y: 30, w: 165, h: 380, label: "Public sources", g: "src" },
  { x: 190, y: 30, w: 440, h: 590, label: "Worker server · Azure VM", g: "vm" },
  { x: 648, y: 30, w: 175, h: 480, label: "Storage", g: "store" },
  { x: 840, y: 30, w: 195, h: 590, label: "Cloudflare", g: "cf" },
  { x: 1050, y: 30, w: 140, h: 590, label: "People", g: "ppl" },
];

export const archNodes: GNode[] = [
  { id: "src1", x: 22, y: 70, w: 140, h: 56, label: "State legislatures\nsites, feeds, APIs", g: "src" },
  { id: "src2", x: 22, y: 180, w: 140, h: 56, label: "Congress\ngovinfo · congress.gov", g: "src" },
  { id: "src3", x: 22, y: 290, w: 140, h: 56, label: "Public data files\nTIGER · PDC · LDA", g: "src" },
  { id: "cron", x: 205, y: 70, w: 120, h: 52, label: "cron\n~145 entries", g: "vm" },
  { id: "slot", x: 205, y: 170, w: 120, h: 52, label: "flock + slot.sh\nlanes: 2 + 20", g: "vm" },
  { id: "ops", x: 205, y: 540, w: 120, h: 52, label: "Ops jobs\nhealth · backup · warm", g: "vm" },
  { id: "fast", x: 350, y: 70, w: 125, h: 52, label: "Adapters\n57 fast adapters", g: "vm" },
  { id: "osr", x: 350, y: 170, w: 125, h: 52, label: "Open States\nGPL container", g: "vm" },
  { id: "norm", x: 350, y: 270, w: 125, h: 52, label: "Normalizer\ncommit.py", g: "vm" },
  { id: "queue", x: 350, y: 380, w: 125, h: 52, label: "ingest.jobs\nqueue", g: "vm", shape: "pill" },
  { id: "alerts", x: 495, y: 300, w: 125, h: 48, label: "Alerts\nmatch · send · purge", g: "vm" },
  { id: "text", x: 495, y: 370, w: 125, h: 48, label: "Text workers\nfetch · summarize", g: "vm" },
  { id: "reports", x: 495, y: 440, w: 125, h: 48, label: "Report worker\nPDF · DOCX · CSV", g: "vm" },
  { id: "ml", x: 495, y: 510, w: 125, h: 48, label: "ML rollups\nhourly", g: "vm" },
  { id: "pg", x: 663, y: 120, w: 145, h: 170, label: "Postgres 17\nos · ingest · core\nml · app", g: "store", shape: "db" },
  { id: "r2", x: 663, y: 370, w: 145, h: 90, label: "Cloudflare R2\nraw · text · reports", g: "store", shape: "db" },
  { id: "llm", x: 663, y: 550, w: 145, h: 50, label: "LLM API\nGemini Flash-Lite", g: "ext" },
  { id: "edge", x: 855, y: 70, w: 165, h: 50, label: "Edge cache\nHTML · 60 s", g: "cf" },
  { id: "next", x: 855, y: 170, w: 165, h: 62, label: "Next.js on Workers\n80 pages · 53 APIs", g: "cf" },
  { id: "hyper", x: 855, y: 280, w: 165, h: 50, label: "Hyperdrive\nconnection pool", g: "cf" },
  { id: "dcache", x: 855, y: 370, w: 165, h: 50, label: "Data cache\nR2 + D1 tags", g: "cf" },
  { id: "dobj", x: 855, y: 460, w: 165, h: 50, label: "Durable Object · KV\nlive · OAuth", g: "cf" },
  { id: "reader", x: 1062, y: 70, w: 118, h: 50, label: "Public readers", g: "ppl" },
  { id: "member", x: 1062, y: 170, w: 118, h: 62, label: "Workspace\nmembers", g: "ppl" },
  { id: "mcp", x: 1062, y: 280, w: 118, h: 50, label: "MCP clients\nAI tools", g: "ppl" },
  { id: "mail", x: 1062, y: 460, w: 118, h: 50, label: "Email · Slack\nvia Resend", g: "ppl" },
];

export const archEdges: GEdge[] = [
  { id: "src1>fast", label: "poll · 1 req/s" },
  { id: "src2>fast", label: "BILLSTATUS · votes" },
  { id: "src1>osr", label: "scrape" },
  { id: "src3>fast", label: "bulk loaders", dashed: true },
  { id: "cron>slot", label: "start" },
  { id: "slot>fast", label: "live lane" },
  { id: "slot>osr", label: "catch-up lane" },
  { id: "slot>ops", label: "other jobs", dashed: true },
  { id: "fast>r2", label: "raw first", lx: 30 },
  { id: "fast>norm", label: "BillSnapshot", fs: "l", ts: "l", fo: -10, to: -10, lx: -30 },
  { id: "osr>pg", label: "writes os.*", fo: -8, to: -40 },
  { id: "pg>norm", label: "reads os (SQL)", fo: 10, to: -12 },
  { id: "norm>pg", label: "core rows · events", fo: 12, to: 50, ly: 14 },
  { id: "norm>queue", label: "enqueue, same tx" },
  { id: "queue>alerts", label: "match_event" },
  { id: "queue>text", label: "fetch_text" },
  { id: "queue>reports", label: "render_report" },
  { id: "alerts>mail", label: "send", lx: 60 },
  { id: "alerts>next", label: "purge (HMAC)", lx: 40 },
  { id: "text>r2", label: "text" },
  { id: "text>llm", label: "summaries" },
  { id: "text>pg", label: "summaries · links", ly: 10 },
  { id: "ml>pg", label: "ml.* tables", fs: "r", ts: "b", to: 40 },
  { id: "reports>r2", label: "files" },
  { id: "reader>edge", label: "GET" },
  { id: "edge>next", label: "miss" },
  { id: "member>next", label: "session" },
  { id: "mcp>next", label: "OAuth · MCP" },
  { id: "next>hyper", label: "SQL" },
  { id: "hyper>pg", label: "RLS per tx" },
  { id: "next>dcache", label: "sharedRead", fs: "l", ts: "l", fo: 20 },
  { id: "next>dobj", label: "live", fs: "r", ts: "r", fo: 20, lx: 30 },
  { id: "next>r2", label: "report files", fs: "l", fo: 25, to: 25 },
  { id: "next>llm", label: "Ask Kestrel", fs: "l", fo: 28, ts: "r" },
  { id: "next>queue", label: "render_report · compare", fs: "l", fo: -20, ts: "r", to: 14, ly: -30 },
];

export const archFlows: Flow[] = [
  {
    id: "ingest",
    label: "Ingest a bill change",
    edges: ["cron>slot", "slot>fast", "src1>fast", "fast>r2", "fast>norm", "norm>pg", "norm>queue", "slot>osr", "src1>osr", "osr>pg", "pg>norm"],
    caption:
      "cron starts a poller in the live lane. It asks the legislature what changed, stores the raw bytes in R2 first, parses a BillSnapshot, and hands it to the normalizer. The normalizer hashes it, writes core rows and events only when the hash changed, and enqueues follow-up jobs in the same transaction. Open States runs in the catch-up lane, writes its own os schema, and the normalizer reads it with SQL only.",
  },
  {
    id: "read",
    label: "Public read",
    edges: ["reader>edge", "edge>next", "next>dcache", "next>hyper", "hyper>pg"],
    caption:
      "An anonymous reader hits the edge cache first (60 s, keyed by URL and deploy). On a miss Next.js renders the page, reading through the shared data cache (fresh for 5 minutes, refreshed in the background) and, when needed, Postgres through Hyperdrive. Pages read precomputed tables only.",
  },
  {
    id: "ws",
    label: "Workspace",
    edges: ["member>next", "next>hyper", "hyper>pg", "next>dobj"],
    caption:
      "A signed-in member's request needs a session and a rate limit. Every query runs in a transaction that first sets app.user_id, so Postgres row-level security and an app-level workspace filter both check membership. Workspace data is never cached. A Durable Object carries the live WebSocket for a workspace.",
  },
  {
    id: "alerts",
    label: "Alerts",
    edges: ["norm>queue", "queue>alerts", "alerts>mail", "alerts>next"],
    caption:
      "Each new event comes with a match_event job. The match role writes one delivery per user, event, and channel; send groups and emails or posts to Slack within a minute of detection; purge tells the web app which bills changed so their cached pages refresh.",
  },
  {
    id: "ai",
    label: "Text and AI",
    edges: ["queue>text", "text>r2", "text>llm", "text>pg", "next>llm", "mcp>next", "member>next"],
    caption:
      "New bill versions become fetch_text jobs. Text workers download, extract, and store the text, then summarize with Gemini Flash-Lite, find related bills with MinHash, and index for full-text search. In the web app, Ask Kestrel and MCP clients call read tools over core and ml data.",
  },
  {
    id: "reports",
    label: "Reports",
    edges: ["member>next", "next>queue", "queue>reports", "reports>r2", "next>r2"],
    caption:
      "A member asks for a client report. The web app inserts the report run and a render_report job in one transaction. The worker renders PDF, DOCX, or CSV on the VM (never in a web request, because of the Workers CPU limit), uploads it to R2, and the web app serves the file.",
  },
];
