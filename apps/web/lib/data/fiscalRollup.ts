// The fiscal roll-up (spec section 18, B5; design spec section 11; K-66, docs/decisions/0248).
//
// Total cost by biennium, fund, and agency over a set of bills, from OFM fiscal notes. Every
// figure is precomputed on the worker server (AGENTS.md rule 25): a session's lines are in
// core.fiscal_rollups, and the workspace's, each list's, and each client's are the `fiscal` panel
// of app.ws_panels, which the insights job rewrites with the dashboard. Opening a page sums nothing.
//
// A note that did not parse is a `not_parsed` line, counted on its own and never as zero. Each
// line lists its notes ("<packageId>:<page>") and bills, so every figure links to its notes.
//
// Both checks apply to the workspace rows (rules 15 and 16): app.can_read limits a guest to their
// client's row, and the query filters by the workspace and, for a guest, their client. A guest
// reads only the `client_lists` lines: the bills on their client's lists, the bills they can open
// (decision 0147).
import type { WorkspaceTx } from "@/lib/db";
import { FISCAL_ADAPTER } from "@/lib/data/fiscalNotes";

export const LINE_KINDS = [
  "total",
  "fund",
  "agency",
  "not_parsed",
  "indeterminate",
  "no_impact",
  "no_note",
  "outside",
] as const;
export type LineKind = (typeof LINE_KINDS)[number];

export type RollupLine = {
  line: LineKind;
  /** "2025-27" on total, fund, and agency lines; "" on a line that only counts. */
  biennium: string;
  /** The fund (the account as printed) or the agency; "" otherwise. */
  label: string;
  /** Whole dollars; null on a line that only counts. */
  amount: number | null;
  notes: string[];
  bill_ids: string[];
};

export type ScopeKind = "workspace" | "list" | "client" | "session";

export type RollupScope = {
  kind: ScopeKind;
  /** The list, client, or session id; null for the whole workspace. */
  id: string | null;
  lines: RollupLine[];
  sources: { adapter: string | null; asOf: string | null }[];
  computedAt: Date | null;
};

export type ScopeChoice = { kind: ScopeKind; id: string | null; name: string };

const UUID = /^[0-9a-f-]{36}$/i;

type PanelRow =
  | { scope: "workspace"; lines: RollupLine[] }
  | { scope: "list"; list_id: string; name: string; lines: RollupLine[] }
  | { scope: "client" | "client_lists"; lines: RollupLine[] };

type StoredPanel = {
  client_id: string | null;
  rows: PanelRow[];
  sources: { adapter: string | null; as_of: string | null }[];
  computed_at: Date;
};

async function panelRows(tx: WorkspaceTx, clientId: string | null): Promise<StoredPanel | null> {
  const params: unknown[] = [tx.ws.id];
  let where = "client_id is null";
  if (clientId) {
    params.push(clientId);
    where = `client_id = $2`;
  }
  const { rows } = await tx.client.query<StoredPanel>(
    `select client_id, rows, sources, computed_at from app.ws_panels
      where workspace_id = $1 and panel = 'fiscal' and ${where}`,
    params,
  );
  return rows[0] ?? null;
}

function scopeOf(kind: ScopeKind, id: string | null, lines: RollupLine[] | undefined, p: StoredPanel | null): RollupScope {
  return {
    kind,
    id,
    lines: lines ?? [],
    sources: (p?.sources ?? []).map((s) => ({ adapter: s.adapter, asOf: s.as_of })),
    computedAt: p ? new Date(p.computed_at) : null,
  };
}

/**
 * The roll-ups a reader can choose: for a member, the whole workspace, each list, each client, and
 * each session with fiscal notes; for a guest, their own client only.
 */
export async function scopeChoices(tx: WorkspaceTx, clients: { id: string; name: string }[]): Promise<ScopeChoice[]> {
  if (tx.ws.role === "guest") {
    const name = tx.ws.clientId ? (clients.find((c) => c.id === tx.ws.clientId)?.name ?? "Your client") : "Your client";
    return tx.ws.clientId ? [{ kind: "client", id: tx.ws.clientId, name }] : [];
  }
  const out: ScopeChoice[] = [{ kind: "workspace", id: null, name: "All tracked bills" }];
  const ws = await panelRows(tx, null);
  for (const r of ws?.rows ?? []) if (r.scope === "list") out.push({ kind: "list", id: r.list_id, name: r.name });
  for (const c of clients) out.push({ kind: "client", id: c.id, name: c.name });
  const { rows } = await tx.client.query<{ id: string; name: string }>(
    `select s.id, j.name || ', ' || s.name as name
       from core.sessions s join core.jurisdictions j on j.id = s.jurisdiction_id
      where exists (select 1 from core.fiscal_rollups r where r.session_id = s.id)
      order by s.start_date desc nulls last, s.identifier desc`,
  );
  for (const s of rows) out.push({ kind: "session", id: s.id, name: s.name });
  return out;
}

/** One roll-up's lines, or null when the reader may not see it. */
export async function rollup(tx: WorkspaceTx, kind: ScopeKind, id: string | null): Promise<RollupScope | null> {
  if (id !== null && !UUID.test(id)) return null;
  const guest = tx.ws.role === "guest";
  if (guest && (kind !== "client" || id !== tx.ws.clientId || !id)) return null;
  if (kind === "session") {
    if (!id) return null;
    const { rows } = await tx.client.query<RollupLine & { amount: string | null; computed_at: Date }>(
      `select line, biennium, label, amount, notes, bill_ids::text[] as bill_ids, computed_at
         from core.fiscal_rollups where session_id = $1`,
      [id],
    );
    if (rows.length === 0) return null;
    const read = await tx.client.query<{ asOf: Date | null }>(
      `select max(finished_at) as "asOf" from ingest.runs where adapter = $1 and status = 'succeeded'`,
      [FISCAL_ADAPTER],
    );
    const asOf = read.rows[0]?.asOf ?? null;
    return {
      kind,
      id,
      lines: sortLines(
        rows.map((r) => ({
          line: r.line,
          biennium: r.biennium,
          label: r.label,
          amount: r.amount === null ? null : Number(r.amount),
          notes: r.notes,
          bill_ids: r.bill_ids,
        })),
      ),
      sources: asOf ? [{ adapter: FISCAL_ADAPTER, asOf: new Date(asOf).toISOString() }] : [],
      computedAt: rows.reduce<Date | null>((m, r) => (!m || r.computed_at > m ? r.computed_at : m), null),
    };
  }
  if (kind === "client") {
    if (!id) return null;
    const p = await panelRows(tx, id);
    // A guest's lines cover only the bills on their client's lists (decision 0147).
    const want = guest ? "client_lists" : "client";
    return scopeOf(kind, id, p?.rows.find((r) => r.scope === want)?.lines, p);
  }
  const p = await panelRows(tx, null);
  if (kind === "list") {
    const row = p?.rows.find((r) => r.scope === "list" && r.list_id === id);
    return row ? scopeOf(kind, id, row.lines, p) : null;
  }
  return scopeOf("workspace", null, p?.rows.find((r) => r.scope === "workspace")?.lines, p);
}

const ORDER = Object.fromEntries(LINE_KINDS.map((k, i) => [k, i])) as Record<LineKind, number>;

/** The worker's order: by biennium, each one's total, funds, then agencies, largest first. */
export function sortLines(lines: RollupLine[]): RollupLine[] {
  return [...lines].sort(
    (a, b) =>
      Number(a.biennium === "") - Number(b.biennium === "") ||
      a.biennium.localeCompare(b.biennium) ||
      ORDER[a.line] - ORDER[b.line] ||
      Math.abs(b.amount ?? 0) - Math.abs(a.amount ?? 0) ||
      a.label.localeCompare(b.label),
  );
}

export type RollupTable = {
  bienniums: string[];
  totals: Map<string, RollupLine>;
  /** Fund or agency rows, largest first by their first biennium's amount. */
  rows: (kind: "fund" | "agency") => { label: string; cells: Map<string, RollupLine> }[];
  /** The lines that only count bills: not parsed, indeterminate, and so on. */
  count: (kind: Exclude<LineKind, "total" | "fund" | "agency">) => RollupLine | undefined;
};

/** The lines arranged as the table prints them: a column per biennium. */
export function rollupTable(lines: RollupLine[]): RollupTable {
  const bienniums = [...new Set(lines.filter((l) => l.biennium).map((l) => l.biennium))].sort();
  const totals = new Map(lines.filter((l) => l.line === "total").map((l) => [l.biennium, l]));
  const rows = (kind: "fund" | "agency") => {
    const by = new Map<string, Map<string, RollupLine>>();
    for (const l of lines) {
      if (l.line !== kind) continue;
      const cells = by.get(l.label) ?? new Map<string, RollupLine>();
      cells.set(l.biennium, l);
      by.set(l.label, cells);
    }
    const size = (cells: Map<string, RollupLine>) => Math.abs(cells.get(bienniums[0] ?? "")?.amount ?? 0);
    return [...by]
      .map(([label, cells]) => ({ label, cells }))
      .sort((a, b) => size(b.cells) - size(a.cells) || a.label.localeCompare(b.label));
  };
  const count = (kind: LineKind) => lines.find((l) => l.line === kind && !l.biennium);
  return { bienniums, totals, rows, count };
}

/** One line, by its kind, biennium, and label. */
export function findLine(lines: RollupLine[], line: string, biennium: string, label: string): RollupLine | undefined {
  return lines.find((l) => l.line === line && l.biennium === biennium && l.label === label);
}

/** What a figure stands for, as URL parameters for the notes page. */
export type FigureRef = { kind: ScopeKind; id: string | null; line: LineKind; biennium?: string; label?: string };

export function notesHref(slug: string, f: FigureRef): string {
  const u = new URLSearchParams();
  u.set("scope", f.kind);
  if (f.id) u.set("id", f.id);
  u.set("line", f.line);
  if (f.biennium) u.set("biennium", f.biennium);
  if (f.label) u.set("label", f.label);
  return `/w/${slug}/insights/fiscal/notes?${u.toString()}`;
}

export function rollupHref(slug: string, kind: ScopeKind, id: string | null): string {
  if (kind === "workspace") return `/w/${slug}/insights/fiscal`;
  return `/w/${slug}/insights/fiscal?scope=${kind}&id=${id ?? ""}`;
}

export type NoteBehind = {
  /** "<packageId>:<page>", or "<packageId>" for a package with no notes. */
  ref: string;
  packageId: number;
  billId: string;
  identifier: string;
  abbr: string;
  session: string;
  billType: string;
  baseNumber: number;
  agency: string | null;
  parseStatus: string;
  impact: string | null;
  /** The note's page in OFM's PDF, or the package PDF. */
  sourceUrl: string;
  publishedOn: string;
};

/** The notes a line names, in the line's order. Key lookups only. */
export async function notesBehind(tx: WorkspaceTx, refs: string[]): Promise<NoteBehind[]> {
  const parsed = refs
    .slice(0, 2000)
    .map((r) => /^(\d+)(?::(\d+))?$/.exec(r))
    .filter((m): m is RegExpExecArray => m !== null)
    .map((m) => ({ ref: m[0], pkg: Number(m[1]), page: m[2] === undefined ? null : Number(m[2]) }));
  if (parsed.length === 0) return [];
  const { rows } = await tx.client.query<NoteBehind & { page: number | null }>(
    `select p.package_id as "packageId", n.page, b.id as "billId", b.identifier, j.abbr, s.identifier as session,
            b.bill_type as "billType", b.base_number as "baseNumber", n.agency,
            coalesce(n.parse_status, p.parse_status) as "parseStatus", n.impact,
            coalesce(n.source_url, p.source_url) as "sourceUrl",
            coalesce(p.published_on, p.first_seen_at::date)::text as "publishedOn"
       from core.fiscal_note_packages p
       join core.bills b on b.id = p.bill_id
       join core.sessions s on s.id = b.session_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
       left join core.fiscal_notes n on n.package_id = p.package_id
      where p.package_id = any($1::int[])`,
    [[...new Set(parsed.map((p) => p.pkg))]],
  );
  const byRef = new Map<string, NoteBehind>();
  for (const { page, ...r } of rows) {
    // A package with no notes comes back once, with no page: its ref is the package alone.
    byRef.set(page === null ? String(r.packageId) : `${r.packageId}:${page}`, { ...r, ref: "" });
  }
  return parsed.flatMap((p) => {
    const n = byRef.get(p.ref);
    return n ? [{ ...n, ref: p.ref }] : [];
  });
}

export type BillBehind = {
  billId: string;
  identifier: string;
  title: string;
  abbr: string;
  session: string;
  billType: string;
  baseNumber: number;
};

/** The bills a line names, by bill number. Key lookups only. */
export async function billsBehind(tx: WorkspaceTx, ids: string[]): Promise<BillBehind[]> {
  const clean = ids.filter((id) => UUID.test(id)).slice(0, 2000);
  if (clean.length === 0) return [];
  const { rows } = await tx.client.query<BillBehind>(
    `select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, j.abbr,
            s.identifier as session, b.bill_type as "billType", b.base_number as "baseNumber"
       from core.bills b
       join core.sessions s on s.id = b.session_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
      where b.id = any($1::uuid[])
      order by b.bill_type, b.base_number`,
    [clean],
  );
  return rows;
}
