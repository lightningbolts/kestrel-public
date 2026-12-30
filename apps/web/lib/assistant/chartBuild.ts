// Building one chart from what the turn's tools returned (K-1071, decision 0935): the server's half of
// chart.ts, and the tool the model calls.
import { numbersIn } from "@/lib/ai/checks";
import { CHART_KINDS, MAX_ANSWERS, MAX_ROWS, MAX_SERIES, isBlank, stateOf, words, type ChartKind, type ChartRow, type ChatChart } from "./chart";
import { isPlainObject, type HandleRow, type HandleStore } from "./handles";

/** Rows the model may copy out of a result too small to have a handle. */
const MAX_COPIED = 60;
/** Under this many bills a chart is a table (AGENTS.md section 8). */
const MIN_BILLS = 20;

export type BuiltChart = { ok: true; chart: ChatChart; summary: string } | { ok: false; message: string };
const no = (message: string): BuiltChart => ({ ok: false, message });

/** A figure, or a count Postgres sent as text. */
function figure(value: unknown): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  return typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value.trim()) ? Number(value) : null;
}

type Source = { rows: HandleRow[]; label: string; value: string; series?: string; link?: string; partial: boolean; asOf?: string; note?: string; kinds?: true };

/** The rows a chart is drawn from: a handle's, or copied ones whose every figure a tool returned. */
function read(args: Record<string, unknown>, store: HandleStore, source: readonly string[]): Source | string {
  const name = (key: string) => (typeof args[key] === "string" && args[key] ? (args[key] as string) : undefined);
  if (args.handle !== undefined) {
    const handle = typeof args.handle === "string" ? store.list().find((h) => h.id === args.handle) : undefined;
    if (!handle) return `There is no result handle ${String(args.handle)} in this turn.`;
    const [label, value, series, link] = [name("label"), name("value"), name("series"), name("link")];
    if (!label || !value) return "show_chart needs the names of the label and value columns.";
    for (const column of [label, value, series, link]) {
      if (column && !handle.columns.includes(column)) return `${handle.id} has no column ${column}. Its columns are ${handle.columns.join(", ")}.`;
    }
    const capped = isPlainObject(handle.meta) && handle.meta.capped === true;
    // Only Kestrel's own tool may put a note or a reading date under a chart.
    const law = handle.tool === "get_topic_law" && isPlainObject(handle.meta) ? handle.meta : null;
    return { rows: [...store.rows(handle.id)], label, value, series, link, partial: handle.truncated || capped, ...(law ? { asOf: words(law.read_on), note: words(law.read_by, 300), ...(law.kinds === true && value === "answer" ? { kinds: true as const } : {}) } : {}) };
  }
  if (!Array.isArray(args.rows) || args.rows.length === 0 || !args.rows.every(isPlainObject)) {
    return "show_chart needs a result handle, or rows copied from a tool result.";
  }
  if (args.rows.length > MAX_COPIED) return `show_chart takes at most ${MAX_COPIED} copied rows. Use a result handle for more.`;
  const text = source.join("\n\n");
  const known = new Set(numbersIn(text));
  const said = text.toLowerCase();
  for (const row of args.rows) {
    const n = figure(row.value);
    const found = n !== null ? [...numbersIn(String(row.value))].every((x) => known.has(x)) : said.includes(words(row.value).toLowerCase());
    if (!found || words(row.value) === "") return `No tool result in this turn holds ${words(row.value) || "a value"} for ${words(row.label) || "a row"}. Copy the values exactly, or compute them with run_code first.`;
  }
  return { rows: args.rows, label: "label", value: "value", series: "series", link: "link", partial: false };
}

/** A figure's place in time, when a label is a date, a month, or a year. */
const when = (label: string) => (/^\d{4}(-\d{2}){0,2}/.test(label) ? label : null);

/**
 * Build one chart, or say plainly what to fix. `urls` holds the addresses this turn's tools returned:
 * a row links to a page only when it is one of them, so a made-up address is dropped.
 */
export function buildChart(
  id: string,
  args: Record<string, unknown>,
  from: { store: HandleStore; source: readonly string[]; urls: ReadonlySet<string>; origin: string; now: number },
): BuiltChart {
  const asked = CHART_KINDS.find((k) => k === args.kind);
  if (!asked) return no(`show_chart draws one of ${CHART_KINDS.join(", ")}.`);
  const title = words(args.title);
  if (!title) return no("show_chart needs a title that says what is counted.");
  const unit = words(args.unit, 40);
  const data = read(args, from.store, from.source);
  if (typeof data === "string") return no(data);

  const origin = from.origin.replace(/\/+$/, "");
  const link = (value: unknown) => {
    if (typeof value !== "string" || !value) return undefined;
    const full = value.startsWith("/") && !value.startsWith("//") ? origin + value : value;
    return full.startsWith(`${origin}/`) && from.urls.has(full) ? full.slice(origin.length) : undefined;
  };
  let kind: ChartKind = asked;
  let rows: ChartRow[] = [];
  for (const row of data.rows) {
    const label = words(row[data.label]);
    if (!label) continue;
    const value = figure(row[data.value]);
    const text = value === null ? words(row[data.value]) : "";
    const series = data.series ? words(row[data.series], 60) : "";
    const href = data.link ? link(row[data.link]) : undefined;
    rows.push({ label, value, ...(text ? { text } : {}), ...(series ? { series } : {}), ...(href ? { href } : {}) });
  }
  if (rows.length === 0) return no("That result has no rows to draw.");

  const seen = new Set<string>();
  for (const row of rows) {
    const key = JSON.stringify([row.series ?? "", kind === "map" ? stateOf(row.label) ?? row.label : row.label]);
    if (kind !== "table" && seen.has(key)) return no(`${row.label} appears more than once. Group the rows by ${data.label} first${kind === "line" ? ", or name a series column" : ""}.`);
    seen.add(key);
  }
  let order: string[] | undefined;
  if (kind === "map") {
    const stray = rows.find((row) => !stateOf(row.label));
    if (stray) return no(`${stray.label} is not a state. A map takes one row for each state.`);
    if (rows.some((row) => row.value === null)) {
      order = Array.isArray(args.order) ? args.order.map((v) => words(v)).filter(Boolean) : [];
      order = order.filter((v) => !isBlank(v));
      const missing = rows.find((row) => !isBlank(row.text) && !order!.includes(row.text ?? String(row.value)));
      if (missing) return no(`A map of words needs \`order\`: every value, from least to most. It lacks ${missing.text ?? missing.value}.`);
      if (order.length > MAX_ANSWERS) return no(`A map shows at most ${MAX_ANSWERS} different values.`);
    }
  } else if (kind !== "table" && rows.some((row) => row.value === null)) {
    return no(`${data.value} is not a number in every row. Use a table, or a map for one answer a state.`);
  }
  if (kind === "bar" && rows.some((row) => row.series)) return no("A bar chart takes one figure for each label. Leave out series, or use a table.");
  if (kind === "bar" && rows.some((row) => row.value! < 0)) kind = "table";
  if (kind === "line") {
    const names = new Set(rows.map((row) => row.series ?? ""));
    if (names.size > MAX_SERIES) return no(`A line chart shows at most ${MAX_SERIES} series.`);
    if (new Set(rows.map((row) => row.label)).size < 3) kind = "table";
    else if (rows.every((row) => when(row.label))) rows = rows.toSorted((a, b) => (a.label < b.label ? -1 : a.label > b.label ? 1 : 0));
  }
  if (rows.length > MAX_ROWS[kind]) return no(`A ${kind} shows at most ${MAX_ROWS[kind]} rows, and this has ${rows.length}. Ask for fewer, such as the largest.`);
  const total = rows.reduce((sum, row) => sum + (row.value ?? 0), 0);
  const few = kind !== "table" && !order && /\bbills?\b/i.test(unit) && total < MIN_BILLS;
  if (few) kind = "table";

  const chart: ChatChart = {
    id, kind, title, unit, rows, asOf: data.asOf ?? new Date(from.now).toISOString().slice(0, 10),
    ...(order ? { order } : {}), ...(order && data.kinds ? { kinds: true as const } : {}), ...(data.partial ? { partial: true } : {}), ...(data.note ? { note: data.note } : {}),
  };
  const drawn = kind === asked ? `Drawn as a ${kind}` : `Drawn as a table${few ? `, because fewer than ${MIN_BILLS} bills are behind it` : ""}`;
  return { ok: true, chart, summary: `${drawn} above your answer: ${title}, ${rows.length} rows. Do not repeat its rows; say what it shows.` };
}

// COPY: Neon
export const SHOW_CHART_TOOL = {
  name: "show_chart",
  description:
    "Draw a chart in the chat, above your answer: a bar chart to compare counts, a line for change over time, a map for one value a state, or a table. " +
    "Use it whenever the question asks to see, compare, rank, or map something, or when more than five figures answer it. " +
    "Name a result handle and its columns, or copy rows from a tool result in this turn. Kestrel draws only values a tool returned, so group and count with query, or compute with run_code, first.",
  inputSchema: {
    type: "object" as const,
    properties: {
      kind: { type: "string", enum: [...CHART_KINDS] },
      title: { type: "string", description: "What is counted, where, and when, such as \"Housing bills introduced by state, 2025-26\"." },
      unit: { type: "string", description: "What the figures count, such as bills or dollars." },
      handle: { type: "string", description: "The result handle to draw, such as r1." },
      label: { type: "string", description: "With a handle: the column of labels. For a map, state names or two-letter codes." },
      value: { type: "string", description: "With a handle: the column of figures. For a map it may be a column of answers." },
      series: { type: "string", description: "With a handle, for a line only: the column that splits it into at most four lines." },
      link: { type: "string", description: "With a handle: the column of Kestrel page addresses, so each row opens its record." },
      rows: {
        type: "array",
        description: "Without a handle: rows copied exactly from a tool result in this turn.",
        items: {
          type: "object",
          properties: {
            label: { type: "string" },
            value: { type: "string", description: "The figure or answer, exactly as the tool gave it." },
            series: { type: "string" },
            link: { type: "string" },
          },
          required: ["label", "value"],
          additionalProperties: false,
        },
      },
      order: { type: "array", items: { type: "string" }, description: "For a map of answers: every answer, from least to most." },
    },
    required: ["kind", "title"],
    additionalProperties: false,
  },
};
