// Facts about one dashboard (K-726, decision 0702; plan 3.1). Uses dashboard(), the page's own
// read of the precomputed ml.dashboard_panels facts and ml.dashboard_figures, so a generate miss
// runs no count (rule 25). A part names one panel; the panel's facts, its figures, and its
// computed_at are the subject. "national" reads the one-row ml.dashboard_national payload, which
// the dashboards index shows on /dashboards.
import type { ClientBase } from "pg";
import {
  dashboard,
  figureHref,
  legislaturesFrom,
  SUMMARY_MEASURES,
  type Figure,
  type National,
  type Panel,
  type SummaryMeasure,
} from "@/lib/data/dashboards";
import { formatCount } from "@/lib/format";
import { formatValue, PANEL_TITLES } from "@/lib/dashboardFormat";
import { isBillTypeGroup, type BillTypeGroup } from "@/lib/map/billTypes";
import type { FactsBuilder } from "../facts";
import type { SubjectFact } from "../presets";
import { assemble, clean, fact, newestIso } from "./util";

/** The caps that keep a whole dashboard's block compact. */
const MAX_PANELS = 12;
const MAX_FIGURES_PER_PANEL = 8;
const MAX_FIGURES = 48;
const MAX_FIGURES_FOR_PART = 24;

/** The scope and bill type a dashboard subject base names ("wa", "us.bills"). */
function scopeAndType(base: string): { scope: string; type: BillTypeGroup } | null {
  const dot = base.indexOf(".");
  const scope = dot < 0 ? base : base.slice(0, dot);
  const raw = dot < 0 ? "all" : base.slice(dot + 1);
  if (!/^[a-z][a-z0-9-]{0,39}$/.test(scope) || !isBillTypeGroup(raw)) return null;
  return { scope, type: raw };
}

/** The panel's facts worth stating in words (the counts are the figures). */
function panelFacts(panel: Panel, chambers: { id: string; name: string }[]): SubjectFact[] {
  const facts: SubjectFact[] = [];
  const control = panel.facts?.control as Record<string, { name?: string; majority?: string | null }> | undefined;
  if (control) {
    for (const [chamberId, row] of Object.entries(control)) {
      if (!row?.majority) continue;
      const name = chambers.find((c) => c.id === chamberId)?.name ?? row.name ?? chamberId;
      facts.push(fact("control", `Control of ${name}: ${row.majority}`));
    }
  }
  if (panel.facts?.loaded === false) {
    facts.push(fact("loaded", "This dashboard has no data loaded yet."));
  }
  return facts;
}

/** The one-row national payload: one primary-key read, the page's own /dashboards data. */
export const NATIONAL_SQL = `select n.payload, n.computed_at as "computedAt"
  from ml.dashboard_national n
 where n.id`;

type NationalRow = { payload: National; computedAt: Date };

/** Facts for the national dashboards index, from the stored national row. */
async function nationalFacts(client: ClientBase) {
  const row = (await client.query<NationalRow>(NATIONAL_SQL)).rows[0];
  if (!row) return null;
  const { states, congress } = legislaturesFrom(row.payload);
  const all = congress ? [congress, ...states] : states;
  const label = "National dashboard";
  const facts: SubjectFact[] = [];
  facts.push(fact("legislatures", `Legislatures: ${formatCount(all.length)}`, "/dashboards"));
  if (all.length === 0) {
    facts.push(fact("legislatures", "No legislatures are recorded yet.", "/dashboards"));
  }
  let shown = 0;
  for (const l of all.slice(0, MAX_PANELS)) {
    if (shown >= MAX_FIGURES) break;
    let inPanel = 0;
    for (const measure of SUMMARY_MEASURES) {
      if (inPanel >= MAX_FIGURES_PER_PANEL || shown >= MAX_FIGURES) break;
      const f = l.figures[measure as SummaryMeasure];
      if (!f) continue;
      facts.push(fact("figure", `${l.name} - ${clean(f.label)}: ${formatValue(f)}`, figureHref(f.id)));
      inPanel += 1;
      shown += 1;
    }
    if (inPanel === 0) facts.push(fact("figure", `${l.name}: no figures recorded`, "/dashboards"));
  }
  return { label, asOf: row.computedAt.toISOString(), ...assemble(label, facts) };
}

export const dashboardFacts: FactsBuilder = async (client, _subjectId, ctx) => {
  if (ctx.ref.base === "national") {
    // The national index has no one panel to name; a part of it does not exist.
    if (ctx.ref.part) return null;
    return nationalFacts(client);
  }
  const parsed = scopeAndType(ctx.ref.base);
  if (!parsed) return null;
  const { scope, type } = parsed;
  const d = await dashboard(client, scope, type);
  if (!d) return null;
  const part = ctx.ref.part;
  const chosen = part
    ? d.panels.filter((p) => p.name === part && p.panel !== null)
    : d.panels.filter((p) => p.panel !== null).slice(0, MAX_PANELS);
  if (part && chosen.length === 0) return null;

  const typeQuery = type === "all" ? "" : `?type=${type}`;
  const dashboardHref = `/dashboards/${scope}${typeQuery}`;
  const label = part
    ? `${d.title} dashboard, ${PANEL_TITLES[part as keyof typeof PANEL_TITLES] ?? part}`
    : `${d.title} dashboard`;
  const facts: SubjectFact[] = [];
  let shown = 0;
  for (const { name, panel } of chosen) {
    if (!panel || shown >= MAX_FIGURES) break;
    const title = PANEL_TITLES[name] ?? name;
    const panelHref = `${dashboardHref}#panel-${name}`;
    for (const f of panelFacts(panel, d.chambers)) facts.push({ ...f, href: panelHref });
    const perPanel = part ? MAX_FIGURES_FOR_PART : MAX_FIGURES_PER_PANEL;
    for (const f of panel.figures.slice(0, perPanel)) {
      if (shown >= MAX_FIGURES) break;
      // A two-chamber state needs the chamber name, or its two "Democrats" lines look identical.
      const chamber = f.chamberId ? d.chambers.find((c) => c.id === f.chamberId)?.name : null;
      const where = chamber ? `, ${chamber}` : "";
      facts.push(fact("figure", `${title}${where} - ${clean(f.label)}: ${formatValue(f as Figure)}`, figureHref(f.id)));
      shown += 1;
    }
    if (panel.figures.length === 0) {
      facts.push(fact("figure", `${title}: no figures recorded`, panelHref));
    }
  }
  if (chosen.length === 0) {
    facts.push(fact("loaded", "No dashboard panels are recorded for this legislature yet.", dashboardHref));
  }

  const asOf = newestIso(...chosen.map((p) => p.panel?.computedAt ?? null));
  return { label, asOf, ...assemble(label, facts) };
};
